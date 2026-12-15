// surf_fetch: firmware do CrowPanel ESP32-S3 5.79" (792x272, SSD1683).
//
// O servidor (GitHub Action -> GitHub Pages) já entrega cada tela pronta como um
// framebuffer 1bpp de 26 928 bytes (MSB primeiro, linha a linha, bit 1 = preto).
// O firmware só baixa, guarda em cache e copia para o painel:
//
//   https://fpsainz.github.io/surf_fetch/<pico>/<tela>
//     <pico>: quebra-mar | morro-do-maluf
//     <tela>: forecast.bin | forecast_14d.bin | weather.bin
//
// Ciclo:
//   * Na tela principal (forecast.bin), funciona como relógio + estação de surf em modo
//     híbrido: acorda alinhado na virada do minuto via RTC interno + Deep Sleep (~60 s) e
//     faz partial refresh apenas na área do relógio (x=576..792, y=0..48), sem Wi-Fi e
//     sem piscar o resto da tela.
//   * Executa full refresh completo (792x272) sempre que baixa uma nova previsão nos
//     horários de publicação (HH:25 UTC-3, com GET condicional If-None-Match), ao trocar
//     de pico/tela por botão ou portal, ou automaticamente a cada 60 min para eliminar
//     qualquer ghosting acumulado.
//   * Sempre que conecta ao Wi-Fi, sincroniza o RTC via NTP em America/Sao_Paulo (UTC-3).
//   * Os 4 botões acordam o chip (EXT1). Rotativo cima/baixo troca a tela; clique curto
//     no rotativo ou EXIT troca o pico; clique longo (2 s) num deles força o download da
//     tela atual. Depois de um botão, fica acordado alguns segundos aceitando novos
//     cliques e volta a dormir.
//   * Pico e tela ficam na NVS (Preferences); os .bin ficam em cache na LittleFS, com o
//     ETag e a hora da última validação na NVS. Se o cache já foi validado depois da
//     última publicação, a troca de tela por botão nem liga o Wi-Fi.
//   * Wi-Fi: configurado pelo celular (wifi_portal.cpp). Sem rede salva, ou segurando
//     EXIT ao ligar/resetar, a placa abre a rede "SurfFetch-XXXX" e mostra um QR code;
//     a página escolhe a rede da casa, testa e salva na NVS. secrets.h é opcional.
//   * Segurança: um guarda independente põe o chip em deep sleep 45 s depois da última
//     interação, aconteça o que acontecer (Wi-Fi, TLS ou BUSY do painel travados), e o
//     watchdog de tarefas reinicia o chip se nem o guarda rodar. Depois de um reset por
//     watchdog/pânico/brownout, o firmware volta a dormir sem tentar nada.

#include <Arduino.h>
#include <HTTPClient.h>
#include <LittleFS.h>
#include <Preferences.h>
#include <SPI.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <driver/gpio.h>
#include <driver/rtc_io.h>
#include <esp_sleep.h>
#include <esp_sntp.h>
#include <esp_system.h>
#include <esp_task_wdt.h>
#include <time.h>

// GxEPD2_BW::display(bool) esconde Adafruit_GFX::display(): aviso das bibliotecas, que
// o GCC aponta no cabeçalho delas. Silenciado só aqui; o resto do arquivo segue com avisos.
#pragma GCC diagnostic push
#pragma GCC diagnostic ignored "-Woverloaded-virtual"
#include <Fonts/FreeSans12pt7b.h>
#include <Fonts/FreeSans9pt7b.h>
#include <Fonts/FreeSansBold12pt7b.h>
#include <Fonts/FreeSansBold18pt7b.h>
#include <Fonts/FreeSansBold9pt7b.h>
#include <GxEPD2_BW.h>
#pragma GCC diagnostic pop

#include <qrcode.h>  // gerador de QR do ESP-IDF (espressif/qrcode)

#include "freshness.h"
#include "wifi_portal.h"

// Opcional: o jeito normal é configurar o Wi-Fi pelo celular (portal). Se existir, o
// secrets.h só serve de rede padrão enquanto nada foi salvo pelo portal.
#if __has_include("secrets.h")
#include "secrets.h"
#endif

// ---------------------------------------------------------------- configuração

static const char *BASE_URL = "https://fpsainz.github.io/surf_fetch";
static const char *SPOTS[] = {"quebra-mar", "morro-do-maluf"};
static const char *SCREENS[] = {"forecast.bin", "forecast_14d.bin", "weather.bin"};
constexpr int N_SPOTS = sizeof(SPOTS) / sizeof(SPOTS[0]);
constexpr int N_SCREENS = sizeof(SCREENS) / sizeof(SCREENS[0]);

static const char *TZ_INFO = "<-03>3";  // Brasília, sem horário de verão (POSIX: sinal invertido)
static const char *NTP_1 = "a.st1.ntp.br";
static const char *NTP_2 = "pool.ntp.org";

// Acorda em HH:25. A Action roda em HH:15 (cron "15 9-23,0" + "15 3,6" UTC), e o deploy
// do Pages leva alguns minutos. Só vale acordar nas horas em que ela publica:
// 00h, 03h e 06h..21h no horário de Brasília. Mudou o cron? Mude esta máscara.
// Se às HH:25 o arquivo ainda é da publicação anterior (Last-Modified antes de HH:15),
// confere de novo às HH:40 e HH:55: veja freshness.h.
constexpr int WAKE_MINUTE = 25;
constexpr uint32_t UPDATE_HOURS =
    (1UL << 0) | (1UL << 3) | (((1UL << 22) - 1) & ~((1UL << 6) - 1));  // 0, 3, 6..21

constexpr uint32_t FALLBACK_SLEEP_S = 60 * 60;  // sem relógio válido: tenta de novo em 1 h
constexpr uint32_t FULL_REFRESH_INTERVAL_S = 60 * 60;  // limpeza completa periódica (anti-ghosting)
constexpr uint32_t SYNC_RETRY_BACKOFF_S = 15 * 60;     // espera antes de tentar a rede de novo se o sync falhar
constexpr uint32_t MIN_GAP_AFTER_TIMER_S = 15 * 60;    // o RTC pode acordar alguns min cedo
constexpr uint32_t MIN_GAP_AFTER_BUTTON_S = 60;
constexpr uint32_t INTERACTIVE_IDLE_MS = 15000;  // janela para novos cliques após um botão
constexpr uint32_t LONG_PRESS_MS = 2000;         // clique longo: força o download
constexpr uint32_t PORTAL_HOLD_MS = 1000;        // EXIT segurado no boot: abre o portal

// Área reservada no cabeçalho invertido de forecast.bin (x=580..792, y=0..48).
// Alinhada em múltiplo de 8 px (576 = 72*8, largura 216 = 27*8) para o controlador SSD1683;
// o divisório branco gerado pelo Python fica em x=572, deixando 576..792 100% preto puro.
constexpr int16_t CLOCK_X = 576;
constexpr int16_t CLOCK_Y = 0;
constexpr int16_t CLOCK_W = 792 - CLOCK_X;  // 216
constexpr int16_t CLOCK_H = 48;

// Orçamento de tempo acordado. O pior caso legítimo (reconexão rápida falha + conexão
// completa + NTP + HTTPS + refresh) fica em ~38 s, abaixo do limite rígido.
constexpr uint32_t WIFI_FAST_TIMEOUT_MS = 5000;
constexpr uint32_t WIFI_TIMEOUT_MS = 12000;
constexpr uint32_t NTP_TIMEOUT_MS = 5000;
constexpr uint16_t HTTP_TIMEOUT_MS = 10000;
constexpr uint32_t HARD_AWAKE_LIMIT_MS = 45000;  // sem interação: deep sleep na marra
constexpr uint32_t TASK_WDT_TIMEOUT_MS = 60000;  // última linha: reset se nem o guarda rodar
constexpr uint8_t GUARD_TRIPS_MAX = 3;  // sonos forçados seguidos antes de desistir do relógio

// ---------------------------------------------------------------- hardware

constexpr int W = 792, H = 272;
constexpr size_t FRAME_BYTES = (W / 8) * H;
static_assert(FRAME_BYTES == 26928, "framebuffer 792x272 1bpp");

constexpr int PIN_EPD_PWR = 7;
constexpr int PIN_EPD_MOSI = 11;
constexpr int PIN_EPD_CLK = 12;
constexpr int PIN_EPD_CS = 45;
constexpr int PIN_EPD_DC = 46;
constexpr int PIN_EPD_RST = 47;
constexpr int PIN_EPD_BUSY = 48;

// Mapa do código de fábrica da Elecrow (factory_sourecode/5.79_tow/main/main.ino):
// EXIT_KEY 1, HOME_KEY 2 (MENU, não usado aqui), PRV_KEY 6, NEXT_KEY 4, OK_KEY 5.
constexpr int PIN_ROT_UP = 6;
constexpr int PIN_ROT_DOWN = 4;
constexpr int PIN_ROT_PUSH = 5;
constexpr int PIN_EXIT = 1;
static const int BUTTONS[] = {PIN_ROT_UP, PIN_ROT_DOWN, PIN_ROT_PUSH, PIN_EXIT};  // ativos em LOW

GxEPD2_BW<GxEPD2_579_GDEY0579T93, GxEPD2_579_GDEY0579T93::HEIGHT> display(
    GxEPD2_579_GDEY0579T93(PIN_EPD_CS, PIN_EPD_DC, PIN_EPD_RST, PIN_EPD_BUSY));

// ---------------------------------------------------------------- estado

Preferences prefs;
static uint8_t frame[FRAME_BYTES];
static int spotIdx = 0, screenIdx = 0;
static bool displayReady = false;
static bool wifiTried = false, wifiOk = false;
static volatile bool ntpSynced = false;
static volatile uint32_t awakeDeadline = 0;  // millis() em que o guarda força o sono
static uint32_t stuckButtons = 0;            // bits de GPIO presos em LOW
static WifiCreds creds;
static bool hasCreds = false;

// Canal/BSSID do último AP: reconectar sem varrer economiza ~1-2 s de rádio por ciclo.
RTC_DATA_ATTR static uint8_t rtcBssid[6];
RTC_DATA_ATTR static int32_t rtcChannel = 0;

// Estado do relógio, da última sincronização e do último full refresh preservados no deep sleep.
enum SyncState : uint8_t {
  SYNC_NONE = 0,    // ainda sem sincronização concluída
  SYNC_OK = 1,      // última tentativa de sync (Wi-Fi + NTP/HTTP) teve sucesso
  SYNC_FAILED = 2,  // última tentativa falhou (sem Wi-Fi ou erro HTTP)
};

struct ClockStamp {
  bool valid;
  uint8_t hour;
  uint8_t min;
  uint8_t mday;
  uint8_t mon;        // 1..12
  uint8_t wday;       // 0=DOM .. 6=SAB
  uint8_t syncState;  // SyncState da última tentativa de rede (honesto no deep sleep)
  bool syncTimeValid;
  uint8_t syncHour;
  uint8_t syncMin;
};

RTC_DATA_ATTR static ClockStamp rtcLastClock = {false, 0, 0, 0, 0, 0, SYNC_NONE, false, 0, 0};
RTC_DATA_ATTR static time_t rtcLastFullTs = 0;      // timestamp do último full refresh
RTC_DATA_ATTR static int32_t rtcFullFrameId = -1;   // frameId fisicamente no painel
RTC_DATA_ATTR static uint32_t rtcFullCrc = 0;       // CRC32 do .bin fisicamente no painel
RTC_DATA_ATTR static time_t rtcLastSyncFailTs = 0;  // backoff: Wi-Fi, TLS ou HTTP falhou
RTC_DATA_ATTR static uint8_t rtcGuardTrips = 0;     // sonos forçados pelo guarda seguidos

#define LOG(...) Serial.printf(__VA_ARGS__)

static bool isClockScreen() { return screenIdx == 0; }  // forecast.bin tem a área do relógio
static int frameId() { return spotIdx * N_SCREENS + screenIdx; }
static String key(char prefix, int id) { return String(prefix) + String(id); }  // "e3", "t3"
static String cachePath(int id) { return "/frame" + String(id) + ".bin"; }

static uint32_t crc32(const uint8_t *data, size_t len) {
  uint32_t crc = 0xFFFFFFFF;
  while (len--) {
    crc ^= *data++;
    for (int k = 0; k < 8; k++) crc = (crc >> 1) ^ (0xEDB88320 & (0 - (crc & 1)));
  }
  return ~crc;
}

// ---------------------------------------------------------------- relógio

static bool timeValid() { return time(nullptr) > 1700000000; }  // > nov/2023

static bool isUpdateHour(time_t t) {
  struct tm lt;
  localtime_r(&t, &lt);
  return UPDATE_HOURS & (1UL << lt.tm_hour);
}

static time_t thisHourSlot(time_t now) {
  struct tm lt;
  localtime_r(&now, &lt);
  lt.tm_min = WAKE_MINUTE;
  lt.tm_sec = 0;
  return mktime(&lt);
}

// Próximo HH:25 de publicação a pelo menos `minGap` segundos de agora.
static time_t nextSlot(time_t now, uint32_t minGap) {
  time_t t = thisHourSlot(now);
  while (t < now + (time_t)minGap) t += 3600;
  for (int i = 0; i < 25 && !isUpdateHour(t); i++) t += 3600;
  return t;
}

// Último HH:25 de publicação já passado: um cache validado depois dele está em dia.
static time_t lastSlot(time_t now) {
  time_t t = thisHourSlot(now);
  if (t > now) t -= 3600;
  for (int i = 0; i < 25 && !isUpdateHour(t); i++) t -= 3600;
  return t;
}

static uint32_t secondsToNextSlot(uint32_t minGap) {
  if (!timeValid()) return FALLBACK_SLEEP_S;
  time_t now = time(nullptr);
  return (uint32_t)(nextSlot(now, minGap) - now);
}

// Também arma/desarma o backoff: qualquer falha (Wi-Fi, TLS, HTTP) espera
// SYNC_RETRY_BACKOFF_S antes de o relógio tentar a rede de novo.
static void recordSyncResult(bool ok) {
  if (ok) rtcLastSyncFailTs = 0;
  else if (timeValid()) rtcLastSyncFailTs = time(nullptr);
  prefs.putUChar("sync_st", ok ? SYNC_OK : SYNC_FAILED);
  if (timeValid()) prefs.putUInt("sync_ts", (uint32_t)time(nullptr));
}

static ClockStamp currentClock() {
  ClockStamp c = {false, 0, 0, 0, 0, 0, SYNC_NONE, false, 0, 0};
  c.syncState = prefs.getUChar("sync_st", SYNC_NONE);
  uint32_t syncTs = prefs.getUInt("sync_ts", 0);
  if (syncTs > 1700000000UL) {
    time_t st = (time_t)syncTs;
    struct tm slt;
    localtime_r(&st, &slt);
    c.syncTimeValid = true;
    c.syncHour = (uint8_t)slt.tm_hour;
    c.syncMin = (uint8_t)slt.tm_min;
  }
  if (!timeValid()) return c;
  time_t now = time(nullptr);
  struct tm lt;
  localtime_r(&now, &lt);
  c.valid = true;
  c.hour = (uint8_t)lt.tm_hour;
  c.min = (uint8_t)lt.tm_min;
  c.mday = (uint8_t)lt.tm_mday;
  c.mon = (uint8_t)(lt.tm_mon + 1);
  c.wday = (uint8_t)lt.tm_wday;
  return c;
}

static bool clockChanged(const ClockStamp &a, const ClockStamp &b) {
  if (a.valid != b.valid) return true;
  if (a.syncState != b.syncState || a.syncTimeValid != b.syncTimeValid) return true;
  if (a.syncTimeValid && (a.syncHour != b.syncHour || a.syncMin != b.syncMin)) return true;
  if (!a.valid) return false;
  return a.hour != b.hour || a.min != b.min || a.mday != b.mday || a.mon != b.mon || a.wday != b.wday;
}

// Segundos restantes até a próxima virada exata de minuto (:00).
static uint32_t secondsToNextMinute() {
  if (!timeValid()) return FALLBACK_SLEEP_S;
  time_t now = time(nullptr);
  struct tm lt;
  localtime_r(&now, &lt);
  uint32_t rem = (uint32_t)(60 - lt.tm_sec);
  return rem == 0 ? 60 : rem;
}

// Se o RTC acordou 1-3 s antes da virada do minuto, espera cruzar :00 para desenhar o minuto novo.
static void alignToMinuteBoundary() {
  if (!timeValid()) return;
  time_t now = time(nullptr);
  struct tm lt;
  localtime_r(&now, &lt);
  if (lt.tm_sec >= 57) {
    uint32_t waitMs = (uint32_t)(60 - lt.tm_sec) * 1000UL + 60;
    LOG("RTC acordou cedo (:%02d), aguardando %lu ms para virar o minuto\n", lt.tm_sec,
        (unsigned long)waitMs);
    delay(waitMs);
  }
}

// ---------------------------------------------------------------- deep sleep

// Botão tem prioridade: se o timer e um clique coincidirem, trata como clique.
static esp_sleep_wakeup_cause_t wakeCause() {
#if ESP_IDF_VERSION_MAJOR >= 6
  uint32_t causes = esp_sleep_get_wakeup_causes();
  if (causes & (1UL << ESP_SLEEP_WAKEUP_EXT1)) return ESP_SLEEP_WAKEUP_EXT1;
  if (causes & (1UL << ESP_SLEEP_WAKEUP_TIMER)) return ESP_SLEEP_WAKEUP_TIMER;
  return ESP_SLEEP_WAKEUP_UNDEFINED;
#else
  return esp_sleep_get_wakeup_cause();
#endif
}

// Passo final, comum ao caminho normal e ao de emergência: não toca em Wi-Fi nem SPI,
// só corta a alimentação do painel, arma timer + EXT1 e dorme.
[[noreturn]] static void enterDeepSleep(uint32_t sleepS) {
  pinMode(PIN_EPD_PWR, OUTPUT);
  digitalWrite(PIN_EPD_PWR, LOW);
  gpio_hold_en((gpio_num_t)PIN_EPD_PWR);  // mantém o painel desligado durante o sono
  gpio_deep_sleep_hold_en();

  esp_sleep_enable_timer_wakeup((uint64_t)sleepS * 1000000ULL);

  // EXT1 em LOW com pull-up interno do domínio RTC. Um botão preso em LOW acordaria o
  // chip na hora, então ele fica fora da máscara até ser solto.
  uint64_t mask = 0;
  for (int pin : BUTTONS) {
    if (digitalRead(pin) == LOW) continue;
    mask |= 1ULL << pin;
    rtc_gpio_init((gpio_num_t)pin);
    rtc_gpio_set_direction((gpio_num_t)pin, RTC_GPIO_MODE_INPUT_ONLY);
    rtc_gpio_pullup_en((gpio_num_t)pin);
    rtc_gpio_pulldown_dis((gpio_num_t)pin);
  }
  if (mask) {
    esp_sleep_pd_config(ESP_PD_DOMAIN_RTC_PERIPH, ESP_PD_OPTION_ON);
    // No ESP32-S3 o modo 0 é "qualquer pino em LOW" (ANY_LOW no IDF 5+, ALL_LOW no 4.4).
    esp_sleep_enable_ext1_wakeup(mask, (esp_sleep_ext1_wakeup_mode_t)0);
  }
  esp_deep_sleep_start();
}

// Guarda independente (outra tarefa, outro núcleo, prioridade maior que a do loop):
// se o loop não renovar o prazo, dorme direto, mesmo no meio de um GET ou refresh.
// Na tela do relógio acorda na virada do próximo minuto (o relógio continua andando);
// depois de GUARD_TRIPS_MAX sonos forçados seguidos, dorme até o próximo horário de
// publicação, para um painel ou rádio travado não manter o chip 45 s acordado por minuto.
static void guardTask(void *) {
  for (;;) {
    if ((int32_t)(millis() - awakeDeadline) >= 0) {
      if (rtcGuardTrips < 255) rtcGuardTrips++;
      bool clock = isClockScreen() && timeValid() && rtcGuardTrips < GUARD_TRIPS_MAX;
      esp_rom_printf("Guarda: %lu ms sem interacao, deep sleep forcado (%u seguido(s))\n",
                     (unsigned long)HARD_AWAKE_LIMIT_MS, (unsigned)rtcGuardTrips);
      enterDeepSleep(clock ? secondsToNextMinute() : secondsToNextSlot(MIN_GAP_AFTER_TIMER_S));
    }
    vTaskDelay(pdMS_TO_TICKS(250));
  }
}

// Renova o prazo do guarda e alimenta o watchdog: chamado a cada interação.
static void touchDeadline() {
  awakeDeadline = millis() + HARD_AWAKE_LIMIT_MS;
  esp_task_wdt_reset();
}

static void startSafetyNet() {
  // Só o prazo: a tarefa ainda não está no watchdog, e esp_task_wdt_reset() reclamaria
  // "task not found". Ela entra no watchdog (e é alimentada) logo abaixo.
  awakeDeadline = millis() + HARD_AWAKE_LIMIT_MS;
  xTaskCreatePinnedToCore(guardTask, "guard", 4096, nullptr, configMAX_PRIORITIES - 2,
                          nullptr, 0);
  esp_task_wdt_config_t cfg = {
      .timeout_ms = TASK_WDT_TIMEOUT_MS, .idle_core_mask = 0, .trigger_panic = true};
  if (esp_task_wdt_reconfigure(&cfg) != ESP_OK) esp_task_wdt_init(&cfg);
  esp_task_wdt_add(nullptr);  // a tarefa do setup()/loop()
  esp_task_wdt_reset();
}

static bool crashedLastTime() {
  switch (esp_reset_reason()) {
    case ESP_RST_PANIC:
    case ESP_RST_INT_WDT:
    case ESP_RST_TASK_WDT:
    case ESP_RST_WDT:
    case ESP_RST_BROWNOUT: return true;
    default: return false;
  }
}

// ---------------------------------------------------------------- Wi-Fi + NTP

// Rede salva pelo portal (NVS); se não houver, a do secrets.h, se ele existir.
static bool loadCreds() {
  if (loadWifiCreds(creds)) return true;
#if defined(WIFI_SSID) && defined(WIFI_PASSWORD)
  creds.ssid = WIFI_SSID;
  creds.pass = WIFI_PASSWORD;
  return creds.ssid.length() > 0;
#else
  return false;
#endif
}

static bool waitWifi(uint32_t timeoutMs) {
  uint32_t t0 = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - t0 < timeoutMs) delay(50);
  return WiFi.status() == WL_CONNECTED;
}

// retry: tenta de novo mesmo se já falhou neste ciclo (clique longo).
static bool ensureWifi(bool retry = false) {
  if (wifiOk && WiFi.status() == WL_CONNECTED) return true;
  if (!hasCreds) return false;
  if (wifiTried && !retry) return false;
  wifiTried = true;
  uint32_t t0 = millis();
  WiFi.persistent(false);
  WiFi.mode(WIFI_STA);
  if (rtcChannel > 0) {
    WiFi.begin(creds.ssid.c_str(), creds.pass.c_str(), rtcChannel, rtcBssid, true);
    wifiOk = waitWifi(WIFI_FAST_TIMEOUT_MS);
    if (!wifiOk) {
      WiFi.disconnect();
      rtcChannel = 0;
    }
  }
  if (!wifiOk) {
    WiFi.begin(creds.ssid.c_str(), creds.pass.c_str());
    wifiOk = waitWifi(WIFI_TIMEOUT_MS);
  }
  if (!wifiOk) {
    // status: 1 = rede não encontrada, 4 = conexão recusada (senha?), 6 = desconectado
    LOG("Wi-Fi: falhou (%lu ms, status %d, rede \"%s\")\n", millis() - t0,
        (int)WiFi.status(), creds.ssid.c_str());
    WiFi.disconnect(true);
    WiFi.mode(WIFI_OFF);
    return false;
  }
  rtcChannel = WiFi.channel();
  memcpy(rtcBssid, WiFi.BSSID(), 6);
  LOG("Wi-Fi: ok em %lu ms, RSSI %d dBm\n", millis() - t0, WiFi.RSSI());

  if (!ntpSynced) {
    sntp_set_time_sync_notification_cb([](struct timeval *) { ntpSynced = true; });
    configTzTime(TZ_INFO, NTP_1, NTP_2);
    t0 = millis();
    while (!ntpSynced && millis() - t0 < NTP_TIMEOUT_MS) delay(50);
    LOG("NTP: %s\n", ntpSynced ? "sincronizado" : "sem resposta, mantendo o relógio do RTC");
  }
  return true;
}

static void wifiOff() {
  if (!wifiOk) return;
  WiFi.disconnect(true);
  WiFi.mode(WIFI_OFF);
  wifiOk = false;
}

// ---------------------------------------------------------------- HTTP

// Destino do writeToStream: recusa qualquer byte além de FRAME_BYTES.
class FrameSink : public Stream {
 public:
  explicit FrameSink(uint8_t *buf) : buf_(buf) {}
  size_t write(uint8_t c) override { return write(&c, 1); }
  size_t write(const uint8_t *data, size_t n) override {
    if (len + n > FRAME_BYTES) return 0;
    memcpy(buf_ + len, data, n);
    len += n;
    return n;
  }
  int available() override { return 0; }
  int read() override { return -1; }
  int peek() override { return -1; }
  void flush() override {}
  size_t len = 0;

 private:
  uint8_t *buf_;
};

enum FetchResult { FETCH_NEW, FETCH_NOT_MODIFIED, FETCH_ERROR };

// GET da tela atual. FETCH_NEW: `frame` recebeu os 26 928 bytes e `etagOut` o novo
// ETag. FETCH_NOT_MODIFIED: `frame` não é tocado. FETCH_ERROR: `frame` pode estar sujo.
// `lastModOut`: Last-Modified da resposta em unix time, 0 se não veio (o Pages não o
// manda no 304; quem chama mantém o valor guardado com o cache).
// etag vazio = GET incondicional. bypassCdn: query única para furar o cache de ~10 min
// do CDN do Pages (o arquivo servido é o mesmo; a query é ignorada pelo GitHub).
static FetchResult fetchFrame(const String &etag, bool bypassCdn, String &etagOut,
                              uint32_t &lastModOut) {
  String url = String(BASE_URL) + "/" + SPOTS[spotIdx] + "/" + SCREENS[screenIdx];
  if (bypassCdn) url += "?t=" + String((uint32_t)time(nullptr)) + String(millis());
  // Dado público e sem segredo: sem validar a cadeia TLS evita embutir e manter um CA
  // que o GitHub pode trocar. O pior caso de um MITM é uma imagem errada na tela.
  WiFiClientSecure client;
  client.setInsecure();
  client.setHandshakeTimeout(HTTP_TIMEOUT_MS / 1000);
  HTTPClient http;
  http.setReuse(false);
  http.setConnectTimeout(HTTP_TIMEOUT_MS);
  http.setTimeout(HTTP_TIMEOUT_MS);
  http.setFollowRedirects(HTTPC_STRICT_FOLLOW_REDIRECTS);
  http.setUserAgent("surf-fetch-epaper/1.0");
  if (!http.begin(client, url)) return FETCH_ERROR;
  const char *headers[] = {"ETag", "Last-Modified"};
  http.collectHeaders(headers, 2);
  lastModOut = 0;
  if (etag.length()) http.addHeader("If-None-Match", etag);
  if (bypassCdn) http.addHeader("Cache-Control", "no-cache");

  uint32_t t0 = millis();
  int code = http.GET();
  FetchResult res = FETCH_ERROR;
  if (code == HTTP_CODE_NOT_MODIFIED && etag.length()) {
    res = FETCH_NOT_MODIFIED;
  } else if (code == HTTP_CODE_OK) {
    int size = http.getSize();  // -1 se vier em chunked
    if (size == -1 || size == (int)FRAME_BYTES) {
      FrameSink sink(frame);
      int n = http.writeToStream(&sink);
      if (n == (int)FRAME_BYTES && sink.len == FRAME_BYTES) {
        res = FETCH_NEW;
        etagOut = http.header("ETag");
      } else {
        LOG("HTTP: corpo com %d bytes, esperado %u\n", n, (unsigned)FRAME_BYTES);
      }
    } else {
      LOG("HTTP: Content-Length %d, esperado %u\n", size, (unsigned)FRAME_BYTES);
    }
  }
  if (res != FETCH_ERROR) {
    int64_t lm = freshness::parseHttpDate(http.header("Last-Modified").c_str());
    if (lm > 0 && lm <= (int64_t)UINT32_MAX) lastModOut = (uint32_t)lm;
  }
  LOG("GET %s -> %d (%lu ms)\n", url.c_str(), code, millis() - t0);
  http.end();
  return res;
}

// ---------------------------------------------------------------- cache (LittleFS + NVS)

static bool readCache(int id) {
  File f = LittleFS.open(cachePath(id), "r");
  if (!f) return false;
  bool ok = f.size() == FRAME_BYTES && f.read(frame, FRAME_BYTES) == FRAME_BYTES;
  f.close();
  return ok;
}

static void writeCache(int id, const String &etag) {
  // ETag só é gravado depois do arquivo: um ETag sem o arquivo certo faria o 304 mentir.
  prefs.remove(key('e', id).c_str());
  String tmp = "/tmp.bin";
  File f = LittleFS.open(tmp, "w");
  bool ok = f && f.write(frame, FRAME_BYTES) == FRAME_BYTES;
  if (f) f.close();
  if (ok) {
    LittleFS.remove(cachePath(id));
    ok = LittleFS.rename(tmp, cachePath(id));
  }
  if (ok && etag.length()) prefs.putString(key('e', id).c_str(), etag);
  if (!ok) LOG("Cache: falha ao gravar %s\n", cachePath(id).c_str());
}

// Conferência com sucesso. `lastMod` (0 = não veio) é guardado junto: um 304 não traz
// Last-Modified, mas confirma que a cópia é a mesma de quando ele foi gravado.
// `replaceLastMod`: a cópia mudou (200), então um Last-Modified antigo não vale mais.
static void markChecked(int id, uint32_t lastMod, bool replaceLastMod) {
  if (lastMod) prefs.putUInt(key('m', id).c_str(), lastMod);
  else if (replaceLastMod && prefs.isKey(key('m', id).c_str()))
    prefs.remove(key('m', id).c_str());
  if (timeValid()) prefs.putUInt(key('t', id).c_str(), (uint32_t)time(nullptr));
}

// Próxima conferência da tela `id` (freshness::nextCheckDue), em unix time; 0 = em dia
// até o próximo slot.
static time_t checkDue(int id, time_t now) {
  return (time_t)freshness::nextCheckDue(lastSlot(now), prefs.getUInt(key('t', id).c_str(), 0),
                                         prefs.getUInt(key('m', id).c_str(), 0));
}

// ---------------------------------------------------------------- display

static void displayOn(bool initial) {
  if (displayReady) return;
  gpio_hold_dis((gpio_num_t)PIN_EPD_PWR);
  pinMode(PIN_EPD_PWR, OUTPUT);
  digitalWrite(PIN_EPD_PWR, HIGH);
  delay(10);
  SPI.begin(PIN_EPD_CLK, -1, PIN_EPD_MOSI, PIN_EPD_CS);
  display.epd2.selectSPI(SPI, SPISettings(4000000, MSBFIRST, SPI_MODE0));
  display.init(115200, initial, 2, false);
  display.setRotation(0);
  displayReady = true;
}

static void displayOff() {
  if (displayReady) {
    display.hibernate();
    displayReady = false;
  }
}

// Ícones Wi-Fi 16x12 1-bit (MSB primeiro, bit 1 = aceso) para o indicador de último sync.
static const uint8_t WIFI_OK_BMP[24] PROGMEM = {
    0x0F, 0xF0, 0x38, 0x1C, 0x60, 0x06, 0x03, 0xC0, 0x0E, 0x70, 0x18, 0x18,
    0x03, 0xC0, 0x06, 0x60, 0x00, 0x00, 0x01, 0x80, 0x03, 0xC0, 0x01, 0x80};

// Mesmo ícone cortado por barra diagonal com recorte de 1 px (falha / offline).
static const uint8_t WIFI_OFF_BMP[24] PROGMEM = {
    0x2F, 0xF0, 0x10, 0x1C, 0x68, 0x06, 0x05, 0xC0, 0x0A, 0x70, 0x19, 0x18,
    0x02, 0x80, 0x06, 0x40, 0x00, 0x20, 0x01, 0x90, 0x03, 0xC8, 0x01, 0x84};

// Desenha relógio, data e status da última sincronização na área reservada (x=576..792, y=0..48).
static void drawClockOverlay(const ClockStamp &c) {
  static const char *DOW_STR[] = {"DOM", "SEG", "TER", "QUA", "QUI", "SEX", "SAB"};
  display.fillRect(CLOCK_X, CLOCK_Y, CLOCK_W, CLOCK_H, GxEPD_BLACK);
  display.setTextColor(GxEPD_WHITE);
  display.setTextWrap(false);

  int16_t x1 = 0, y1 = 0;
  uint16_t tw = 0, th = 0;

  // 1. Hora grande à esquerda (x=582..674, FreeSansBold18pt7b: ~85x25 px)
  char hm[12];  // "HH:MM" + folga: evita -Wformat-truncation com unsigned de 32 bits
  if (c.valid) snprintf(hm, sizeof(hm), "%02u:%02u", (unsigned)c.hour, (unsigned)c.min);
  else snprintf(hm, sizeof(hm), "--:--");
  display.setFont(&FreeSansBold18pt7b);
  display.getTextBounds(hm, 0, 0, &x1, &y1, &tw, &th);
  const int16_t timeBoxX = CLOCK_X + 6;
  const int16_t timeBoxW = 92;
  display.setCursor(timeBoxX + (timeBoxW - (int16_t)tw) / 2 - x1,
                    CLOCK_Y + (CLOCK_H + (int16_t)th) / 2 - 1);
  display.print(hm);

  // 2. Data à direita superior (x=684..788, FreeSansBold9pt7b: máx ~93x13 px)
  const int16_t rightX = CLOCK_X + 108;  // 684
  char dateBuf[12];
  if (c.valid)
    snprintf(dateBuf, sizeof(dateBuf), "%s %02u/%02u", DOW_STR[c.wday % 7], (unsigned)c.mday,
             (unsigned)c.mon);
  else
    snprintf(dateBuf, sizeof(dateBuf), "SEM HORA");
  display.setFont(&FreeSansBold9pt7b);
  display.getTextBounds(dateBuf, 0, 0, &x1, &y1, &tw, &th);
  display.setCursor(rightX - x1, CLOCK_Y + 19);
  display.print(dateBuf);

  // 3. Indicador da última sincronização à direita inferior (x=684..788, y=28..41)
  // Reflete o resultado do último sync (NTP + HTTP), sem enganar o estado do rádio no deep sleep.
  const bool syncOk = (c.syncState == SYNC_OK);
  display.drawBitmap(rightX, CLOCK_Y + 29, syncOk ? WIFI_OK_BMP : WIFI_OFF_BMP, 16, 12,
                     GxEPD_WHITE);

  char statusBuf[16];
  if (syncOk) {
    if (c.syncTimeValid)
      snprintf(statusBuf, sizeof(statusBuf), "%02u:%02u", (unsigned)c.syncHour,
               (unsigned)c.syncMin);
    else
      statusBuf[0] = '\0';
  } else if (c.syncState == SYNC_FAILED && c.syncTimeValid) {
    snprintf(statusBuf, sizeof(statusBuf), "Falha %02u:%02u", (unsigned)c.syncHour,
             (unsigned)c.syncMin);
  } else {
    snprintf(statusBuf, sizeof(statusBuf), "Offline");
  }
  if (statusBuf[0]) {
    display.setFont(nullptr);  // fonte 5x7 nítida em 1-bit (6 px/caractere)
    display.setTextSize(1);
    display.setCursor(rightX + 20, CLOCK_Y + 32);
    display.print(statusBuf);
  }
}

// Full refresh completo (792x272): elimina qualquer ghosting acumulado.
static void drawFrameFull() {
  displayOn(true);
  uint32_t t0 = millis();
  ClockStamp clk = currentClock();
  display.setFullWindow();
  display.fillScreen(GxEPD_WHITE);
  display.drawBitmap(0, 0, frame, W, H, GxEPD_BLACK);  // bit 1 = preto, igual ao .bin
  if (isClockScreen()) drawClockOverlay(clk);
  display.display(false);                              // refresh completo, sem fantasma
  LOG("Display: full refresh em %lu ms\n", millis() - t0);
  if (isClockScreen()) {
    rtcLastClock = clk;
    rtcLastFullTs = timeValid() ? time(nullptr) : 0;
    rtcFullFrameId = frameId();
    rtcFullCrc = crc32(frame, FRAME_BYTES);
  } else {
    rtcLastClock.valid = false;
    rtcFullFrameId = -1;
    rtcFullCrc = 0;
  }
}

// Partial refresh regional apenas do relógio (x=576..792, y=0..48), sem piscar o resto da tela.
// Como o deep sleep corta PIN_EPD_PWR (apagando a RAM 0x26/0x24 do SSD1683), quando o painel
// estava desligado restauramos `frame + relógio anterior` em 0x26 via nextPageToPrevious() e
// desenhamos o relógio novo em 0x24: o refresh diferencial só move os pixels alterados no relógio.
static void drawClockPartial(const ClockStamp &nextClk) {
  uint32_t t0 = millis();
  if (!displayReady) {
    if (!readCache(frameId())) {
      LOG("Partial: sem cache para restaurar fundo\n");
      return;
    }
    displayOn(false);  // initial=false: não faz limpeza cheia ao acordar do deep sleep
    display.setFullWindow();
    display.fillScreen(GxEPD_WHITE);
    display.drawBitmap(0, 0, frame, W, H, GxEPD_BLACK);
    drawClockOverlay(rtcLastClock);
    display.nextPageToPrevious();  // sincroniza RAM 0x26 com o que está fisicamente no vidro
    drawClockOverlay(nextClk);     // altera somente x=576..792, y=0..48
    // Durante o refresh o vidro fica num estado intermediário: se o guarda forçar o sono
    // agora, o próximo ciclo vê valid=false e faz um full refresh em vez de um parcial
    // diferencial sobre uma imagem que não é a real.
    rtcLastClock.valid = false;
    display.display(true);         // refresh diferencial parcial (~450 ms)
  } else {
    drawClockOverlay(nextClk);
    rtcLastClock.valid = false;    // idem
    display.displayWindow(CLOCK_X, CLOCK_Y, CLOCK_W, CLOCK_H);
  }
  rtcLastClock = nextClk;          // concluído: volta a ser válido (nextClk.valid)
  LOG("Display: partial refresh relogio (%02u:%02u) em %lu ms\n", (unsigned)nextClk.hour,
      (unsigned)nextClk.min, millis() - t0);
}

static const char *WIFI_HINT = "Para configurar o Wi-Fi: segure EXIT e aperte RESET.";

static void drawMessage(const char *title, const char *detail, const char *hint = nullptr) {
  displayOn(true);
  rtcLastClock.valid = false;
  rtcFullFrameId = -1;
  display.setFullWindow();
  display.fillScreen(GxEPD_WHITE);
  display.setTextColor(GxEPD_BLACK);
  display.setFont(&FreeSansBold18pt7b);
  display.setCursor(24, 70);
  display.print(title);
  display.setFont(&FreeSans12pt7b);
  display.setCursor(24, 130);
  display.print(detail);
  display.setCursor(24, 180);
  display.printf("%s / %s", SPOTS[spotIdx], SCREENS[screenIdx]);
  if (hint) {
    display.setFont(&FreeSans9pt7b);
    display.setCursor(24, 240);
    display.print(hint);
  }
  display.display(false);
}

// QR do padrão "WIFI:" (a câmera do iPhone e do Android entra na rede direto), à esquerda.
static void drawQr(esp_qrcode_handle_t qr) {
  const int box = 248;
  int n = esp_qrcode_get_size(qr);
  int scale = box / (n + 2);  // 1 módulo de margem branca de cada lado, no mínimo
  int side = scale * n;
  int x0 = 12 + (box - side) / 2, y0 = (H - side) / 2;
  for (int y = 0; y < n; y++)
    for (int x = 0; x < n; x++)
      if (esp_qrcode_get_module(qr, x, y))
        display.fillRect(x0 + x * scale, y0 + y * scale, scale, scale, GxEPD_BLACK);
}

static void drawWifiSetup(const char *apSsid, const char *apPass) {
  displayOn(true);
  rtcLastClock.valid = false;
  rtcFullFrameId = -1;
  display.setFullWindow();
  display.fillScreen(GxEPD_WHITE);
  display.setTextColor(GxEPD_BLACK);

  String payload = String("WIFI:T:WPA;S:") + apSsid + ";P:" + apPass + ";;";
  esp_qrcode_config_t cfg = {};
  cfg.display_func = drawQr;
  cfg.max_qrcode_version = 10;
  cfg.qrcode_ecc_level = ESP_QRCODE_ECC_MED;
  cfg.user_data = nullptr;
  if (esp_qrcode_generate(&cfg, payload.c_str()) != ESP_OK) LOG("QR: falhou\n");

  const int x = 284;
  display.setFont(&FreeSansBold18pt7b);
  display.setCursor(x, 42);
  display.print("Configurar o Wi-Fi");
  display.setFont(&FreeSans12pt7b);
  display.setCursor(x, 84);
  display.print("1. Leia o QR com a camera do celular");
  display.setCursor(x, 112);
  display.print("ou entre na rede:");
  display.setFont(&FreeSansBold12pt7b);
  display.setCursor(x + 16, 142);
  display.print(apSsid);
  display.setCursor(x + 16, 170);
  display.printf("senha: %s", apPass);
  display.setFont(&FreeSans12pt7b);
  display.setCursor(x, 206);
  display.print("2. A pagina abre sozinha. Se nao,");
  display.setCursor(x, 234);
  display.print("acesse http://192.168.4.1");
  display.setFont(&FreeSans9pt7b);
  display.setCursor(x, 262);
  display.print("Qualquer botao cancela. Fecha em 5 min sem uso.");
  display.display(false);
}

// ---------------------------------------------------------------- tela atual

enum ShowMode {
  USE_FRESH_CACHE,  // botão: usa o cache se validado após a última publicação
  CLOCK_TICK,       // timer de 1 min (forecast.bin): partial no relógio; Wi-Fi só em slot vencido
  REVALIDATE,       // boot / timer em outras telas: GET condicional (If-None-Match)
  FORCE_DOWNLOAD,   // clique longo: ignora cache e ETag, fura o CDN, sempre redesenha (full)
};

static void rememberShown(int id) {
  prefs.putInt("shown", id);
  prefs.putUInt("shown_crc", crc32(frame, FRAME_BYTES));
}

// Clique longo: baixa a versão mais recente da tela atual, sem cache nem ETag.
static void forceRefresh() {
  const int id = frameId();
  LOG("Clique longo: download forcado de %s/%s\n", SPOTS[spotIdx], SCREENS[screenIdx]);
  if (ensureWifi(true)) {
    String newEtag;
    uint32_t lastMod = 0;
    if (fetchFrame("", true, newEtag, lastMod) == FETCH_NEW) {
      writeCache(id, newEtag);
      markChecked(id, lastMod, true);
      recordSyncResult(true);
      drawFrameFull();  // sempre redesenha completo: confirma o clique longo e limpa ghosting
      rememberShown(id);
      return;
    }
  }
  recordSyncResult(false);
  // Falhou: avisa por 3 s e volta para a última cópia boa, se houver.
  if (!hasCreds) drawMessage("Falha ao atualizar", "Wi-Fi nao configurado.", WIFI_HINT);
  else drawMessage("Falha ao atualizar", wifiOk ? "O servidor nao respondeu." : "Sem Wi-Fi.",
                   wifiOk ? nullptr : WIFI_HINT);
  delay(3000);
  if (readCache(id)) {
    drawFrameFull();
    rememberShown(id);
  } else {
    prefs.putInt("shown", -1);
  }
}

// Garante que o painel mostra (pico, tela) atuais aplicando a estratégia híbrida:
//   * Full refresh: nova previsão, troca de pico/tela, boot, ou a cada 60 min (anti-ghosting).
//   * Partial refresh: atualização de 1 min apenas da região do relógio (x=576..792, y=0..48).
static void showCurrent(ShowMode mode, bool force) {
  if (mode == FORCE_DOWNLOAD) return forceRefresh();

  const int id = frameId();
  bool have = readCache(id);
  time_t now = time(nullptr);
  time_t due = timeValid() ? checkDue(id, now) : 0;
  bool fresh = have && timeValid() && (due == 0 || due > now);

  bool wantNetwork = (mode == REVALIDATE) || !fresh;
  if (wantNetwork && mode == CLOCK_TICK && have && timeValid() && rtcLastSyncFailTs > 0 &&
      now >= rtcLastSyncFailTs && (now - rtcLastSyncFailTs) < (time_t)SYNC_RETRY_BACKOFF_S) {
    wantNetwork = false;  // backoff ativo (Wi-Fi ou servidor): mantém o relógio rodando pelo RTC
  }

  bool fetchedNew = false;
  if (wantNetwork) {
    if (have && timeValid() && !fresh && due != lastSlot(now)) {
      LOG("Publicacao atrasada (Last-Modified antes de HH:15): conferindo de novo\n");
    }
    if (ensureWifi()) {
      String etag = have ? prefs.getString(key('e', id).c_str(), "") : "";
      String newEtag;
      uint32_t lastMod = 0;
      switch (fetchFrame(etag, false, newEtag, lastMod)) {
        case FETCH_NEW:
          writeCache(id, newEtag);
          markChecked(id, lastMod, true);
          recordSyncResult(true);
          have = true;
          fetchedNew = true;
          break;
        case FETCH_NOT_MODIFIED:
          markChecked(id, lastMod, false);
          recordSyncResult(true);
          break;
        case FETCH_ERROR:
          have = readCache(id);  // o download pode ter sujado o buffer
          recordSyncResult(false);
          break;
      }
    } else {
      recordSyncResult(false);
    }
  } else if (mode != CLOCK_TICK) {
    LOG("Cache em dia para %s/%s, sem Wi-Fi\n", SPOTS[spotIdx], SCREENS[screenIdx]);
  }

  int shownId = prefs.getInt("shown", -1);
  if (!have) {
    if (force || shownId != id) {
      if (!hasCreds)
        drawMessage("Wi-Fi nao configurado", "Sem rede salva e sem copia em cache.", WIFI_HINT);
      else
        drawMessage(wifiOk ? "Falha ao baixar a tela" : "Sem Wi-Fi",
                    "Nenhuma copia em cache. Nova tentativa no proximo ciclo.",
                    wifiOk ? nullptr : WIFI_HINT);
      prefs.putInt("shown", -1);
    }
    return;
  }

  uint32_t curCrc = crc32(frame, FRAME_BYTES);
  bool contentChanged = (shownId != id) || (prefs.getUInt("shown_crc", 0) != curCrc);

  if (isClockScreen()) {
    now = time(nullptr);
    ClockStamp clk = currentClock();
    bool rtcOutOfSync = !rtcLastClock.valid || (rtcFullFrameId != id) || (rtcFullCrc != curCrc);
    bool hourlyFullDue = !timeValid() || rtcLastFullTs == 0 ||
                         (now - rtcLastFullTs >= (time_t)FULL_REFRESH_INTERVAL_S);

    if (force || fetchedNew || contentChanged || rtcOutOfSync || hourlyFullDue) {
      if (hourlyFullDue && !force && !fetchedNew && !contentChanged && !rtcOutOfSync) {
        LOG("Limpeza periodica de 60 min (full refresh)\n");
      }
      drawFrameFull();
      rememberShown(id);
      return;
    }
    if (clockChanged(rtcLastClock, clk)) {
      drawClockPartial(clk);
    } else {
      LOG("Relogio e tela inalterados: sem refresh\n");
    }
    return;
  }

  if (!force && !contentChanged) {
    LOG("Tela igual a que esta no painel: sem refresh\n");
    return;
  }
  drawFrameFull();
  rememberShown(id);
}

// ---------------------------------------------------------------- botões

enum Action { ACT_NONE, ACT_PREV, ACT_NEXT, ACT_SPOT, ACT_REFRESH };

// Classifica um clique em `pin`, pressionado desde `since` (millis). Cima/baixo agem na
// hora; clique e EXIT esperam a soltura (curto = troca o pico) ou LONG_PRESS_MS
// segurando (longo = força o download, sem esperar soltar).
static Action readAction(int pin, uint32_t since) {
  if (pin == PIN_ROT_UP) return ACT_PREV;
  if (pin == PIN_ROT_DOWN) return ACT_NEXT;
  if (pin != PIN_ROT_PUSH && pin != PIN_EXIT) return ACT_NONE;
  uint32_t highSince = 0;
  for (;;) {
    if (millis() - since >= LONG_PRESS_MS) return ACT_REFRESH;
    if (digitalRead(pin) == HIGH) {
      if (!highSince) highSince = millis();
      if (millis() - highSince >= 30) return ACT_SPOT;  // soltura estável (debounce)
    } else {
      highSince = 0;
    }
    delay(5);
  }
}

static void handleAction(Action a) {
  switch (a) {
    case ACT_NONE: return;
    case ACT_REFRESH: showCurrent(FORCE_DOWNLOAD, true); return;
    case ACT_PREV: screenIdx = (screenIdx + N_SCREENS - 1) % N_SCREENS; break;
    case ACT_NEXT: screenIdx = (screenIdx + 1) % N_SCREENS; break;
    case ACT_SPOT: spotIdx = (spotIdx + 1) % N_SPOTS; break;
  }
  prefs.putUChar("spot", spotIdx);
  prefs.putUChar("screen", screenIdx);
  LOG("Agora: %s / %s\n", SPOTS[spotIdx], SCREENS[screenIdx]);
  showCurrent(USE_FRESH_CACHE, false);
}

// Espera soltar todos os botões; os que continuam em LOW viram "presos" e são ignorados
// até subirem, para um botão travado não gerar cliques sem fim.
static void waitRelease(uint32_t timeoutMs) {
  uint32_t t0 = millis();
  for (int pin : BUTTONS) {
    while (digitalRead(pin) == LOW && millis() - t0 < timeoutMs) delay(10);
    if (digitalRead(pin) == LOW) stuckButtons |= 1UL << pin;
  }
  delay(30);  // debounce da soltura
}

static int pollButton() {
  for (int pin : BUTTONS) {
    bool low = digitalRead(pin) == LOW;
    if (stuckButtons & (1UL << pin)) {
      if (!low) stuckButtons &= ~(1UL << pin);
      continue;
    }
    if (low) {
      delay(30);
      if (digitalRead(pin) == LOW) return pin;
    }
  }
  return -1;
}

// Após um clique, continua acordado: cada novo clique troca e redesenha.
// Se o minuto virar enquanto estiver acordado na tela do relógio, atualiza por partial refresh.
static void interactiveWindow() {
  uint32_t last = millis();
  while (millis() - last < INTERACTIVE_IDLE_MS) {
    int pin = pollButton();
    if (pin >= 0) {
      touchDeadline();
      handleAction(readAction(pin, millis() - 30));
      waitRelease(3000);
      last = millis();
      touchDeadline();
    } else if (isClockScreen() && rtcLastClock.valid && rtcFullFrameId == frameId()) {
      ClockStamp clk = currentClock();
      if (clockChanged(rtcLastClock, clk)) {
        touchDeadline();
        drawClockPartial(clk);
      }
    }
    esp_task_wdt_reset();
    delay(20);
  }
}

static int buttonFromWakeMask(uint64_t mask) {
  for (int pin : BUTTONS)
    if (mask & (1ULL << pin)) return pin;
  return -1;
}

[[noreturn]] static void goToSleep(bool afterTimer) {
  wifiOff();
  displayOff();
  waitRelease(2000);
  uint32_t sleepS =
      (isClockScreen() && timeValid())
          ? secondsToNextMinute()
          : secondsToNextSlot(afterTimer ? MIN_GAP_AFTER_TIMER_S : MIN_GAP_AFTER_BUTTON_S);
  if (!isClockScreen() && timeValid()) {
    // Publicação atrasada: acorda na próxima tentativa (HH:40/HH:55) em vez do próximo slot.
    // (No relógio não precisa: ele acorda todo minuto e o showCurrent já confere.)
    time_t now = time(nullptr);
    time_t due = checkDue(frameId(), now);
    if (due > now && (uint32_t)(due - now) < sleepS) sleepS = (uint32_t)(due - now);
  }
  rtcGuardTrips = 0;  // ciclo terminou normalmente
  LOG("Dormindo %lu s%s\n", (unsigned long)sleepS, timeValid() ? "" : " (relogio invalido)");
  Serial.flush();
  enterDeepSleep(sleepS);
}

// ---------------------------------------------------------------- portal Wi-Fi

static bool portalTick() {
  touchDeadline();
  return pollButton() < 0;  // qualquer clique cancela
}

// Abre o portal. Salvou: reinicia e já mostra a previsão com a rede nova. Cancelou ou
// ninguém usou: volta para a tela atual e dorme.
[[noreturn]] static void runPortal() {
  LOG("Abrindo o portal de configuracao do Wi-Fi\n");
  waitRelease(3000);  // quem segurou EXIT para entrar não cancela na hora
  PortalResult r = runWifiPortal({drawWifiSetup, portalTick}, hasCreds ? creds.ssid : String());
  wifiTried = wifiOk = false;
  if (r == PORTAL_SAVED) {
    rtcChannel = 0;  // o canal/BSSID guardado era da rede antiga
    prefs.putInt("shown", -1);
    prefs.putUChar("sync_st", SYNC_NONE);
    displayOff();
    Serial.flush();
    ESP.restart();
  }
  hasCreds = loadCreds();
  touchDeadline();
  showCurrent(USE_FRESH_CACHE, true);  // tira as instruções da tela
  goToSleep(false);
}

// O botão está em LOW desde o boot e continua até `ms` (millis desde o boot)?
static bool heldSinceBoot(int pin, uint32_t ms) {
  while (digitalRead(pin) == LOW) {
    if (millis() >= ms) return true;
    delay(10);
  }
  return false;
}

// ---------------------------------------------------------------- setup / loop

void setup() {
  Serial.begin(115200);
  setenv("TZ", TZ_INFO, 1);
  tzset();
  for (int pin : BUTTONS) {
    rtc_gpio_deinit((gpio_num_t)pin);  // devolve o pino do domínio RTC para GPIO comum
    pinMode(pin, INPUT_PULLUP);
  }

  // Um reset por watchdog, pânico ou brownout não tenta de novo agora: dorme até o
  // próximo horário. Evita um laço de travamentos drenando a bateria.
  if (crashedLastTime()) {
    LOG("\nReset por falha (motivo %d): direto para o deep sleep\n", (int)esp_reset_reason());
    Serial.flush();
    enterDeepSleep(secondsToNextSlot(MIN_GAP_AFTER_TIMER_S));
  }
  startSafetyNet();

  esp_sleep_wakeup_cause_t cause = wakeCause();
  uint64_t wakeMask = cause == ESP_SLEEP_WAKEUP_EXT1 ? esp_sleep_get_ext1_wakeup_status() : 0;

  if (!LittleFS.begin(true)) LOG("LittleFS: falhou, seguindo sem cache\n");
  prefs.begin("surf", false);
  spotIdx = prefs.getUChar("spot", 0) % N_SPOTS;
  screenIdx = prefs.getUChar("screen", 0) % N_SCREENS;
  hasCreds = loadCreds();
  LOG("\nAcordou: causa %d, %s / %s, Wi-Fi %s\n", (int)cause, SPOTS[spotIdx],
      SCREENS[screenIdx], hasCreds ? creds.ssid.c_str() : "(nao configurado)");

  switch (cause) {
    case ESP_SLEEP_WAKEUP_TIMER:
      if (isClockScreen()) {
        alignToMinuteBoundary();
        showCurrent(CLOCK_TICK, false);  // partial no relógio; Wi-Fi só quando vence o slot
      } else {
        showCurrent(REVALIDATE, false);  // GET condicional; 304 não toca no painel
      }
      goToSleep(true);
      break;

    case ESP_SLEEP_WAKEUP_EXT1: {
      if (!hasCreds) runPortal();  // sem rede: qualquer botão abre a configuração
      // O botão está apertado desde o boot (millis() == 0): o clique longo conta daí.
      int pin = buttonFromWakeMask(wakeMask);
      if (pin >= 0) handleAction(readAction(pin, 0));
      waitRelease(3000);
      touchDeadline();
      interactiveWindow();
      goToSleep(false);
      break;
    }

    default:  // ligou, reset ou upload: mostra a tela atual e aceita cliques
      if (!hasCreds || heldSinceBoot(PIN_EXIT, PORTAL_HOLD_MS)) runPortal();
      showCurrent(REVALIDATE, true);
      touchDeadline();
      interactiveWindow();
      goToSleep(false);
      break;
  }
}

void loop() {}  // nunca chega aqui: setup() termina em deep sleep
