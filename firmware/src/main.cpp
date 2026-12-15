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
//   * Acorda no minuto :25 (UTC-3) das horas em que a Action publica, conecta, faz um
//     GET condicional (If-None-Match). HTTP 304 = nada mudou: não redesenha a tela.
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
#include <GxEPD2_BW.h>
#pragma GCC diagnostic pop

#include <qrcode.h>  // gerador de QR do ESP-IDF (espressif/qrcode)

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
constexpr int WAKE_MINUTE = 25;
constexpr uint32_t UPDATE_HOURS =
    (1UL << 0) | (1UL << 3) | (((1UL << 22) - 1) & ~((1UL << 6) - 1));  // 0, 3, 6..21

constexpr uint32_t FALLBACK_SLEEP_S = 60 * 60;  // sem relógio válido: tenta de novo em 1 h
constexpr uint32_t MIN_GAP_AFTER_TIMER_S = 15 * 60;  // o RTC pode acordar alguns min cedo
constexpr uint32_t MIN_GAP_AFTER_BUTTON_S = 60;
constexpr uint32_t INTERACTIVE_IDLE_MS = 15000;  // janela para novos cliques após um botão
constexpr uint32_t LONG_PRESS_MS = 2000;         // clique longo: força o download
constexpr uint32_t PORTAL_HOLD_MS = 1000;        // EXIT segurado no boot: abre o portal

// Orçamento de tempo acordado. O pior caso legítimo (reconexão rápida falha + conexão
// completa + NTP + HTTPS + refresh) fica em ~38 s, abaixo do limite rígido.
constexpr uint32_t WIFI_FAST_TIMEOUT_MS = 5000;
constexpr uint32_t WIFI_TIMEOUT_MS = 12000;
constexpr uint32_t NTP_TIMEOUT_MS = 5000;
constexpr uint16_t HTTP_TIMEOUT_MS = 10000;
constexpr uint32_t HARD_AWAKE_LIMIT_MS = 45000;  // sem interação: deep sleep na marra
constexpr uint32_t TASK_WDT_TIMEOUT_MS = 60000;  // última linha: reset se nem o guarda rodar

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

constexpr int PIN_ROT_UP = 1;
constexpr int PIN_ROT_DOWN = 2;
constexpr int PIN_ROT_PUSH = 3;
constexpr int PIN_EXIT = 6;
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

#define LOG(...) Serial.printf(__VA_ARGS__)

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
static void guardTask(void *) {
  for (;;) {
    if ((int32_t)(millis() - awakeDeadline) >= 0) {
      esp_rom_printf("Guarda: %lu ms sem interacao, deep sleep forcado\n",
                     (unsigned long)HARD_AWAKE_LIMIT_MS);
      enterDeepSleep(secondsToNextSlot(MIN_GAP_AFTER_TIMER_S));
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
  touchDeadline();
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
    LOG("Wi-Fi: falhou (%lu ms)\n", millis() - t0);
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
// etag vazio = GET incondicional. bypassCdn: query única para furar o cache de ~10 min
// do CDN do Pages (o arquivo servido é o mesmo; a query é ignorada pelo GitHub).
static FetchResult fetchFrame(const String &etag, bool bypassCdn, String &etagOut) {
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
  const char *headers[] = {"ETag"};
  http.collectHeaders(headers, 1);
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

static void markChecked(int id) {
  if (timeValid()) prefs.putUInt(key('t', id).c_str(), (uint32_t)time(nullptr));
}

// ---------------------------------------------------------------- display

static void displayOn() {
  if (displayReady) return;
  gpio_hold_dis((gpio_num_t)PIN_EPD_PWR);
  pinMode(PIN_EPD_PWR, OUTPUT);
  digitalWrite(PIN_EPD_PWR, HIGH);
  delay(10);
  SPI.begin(PIN_EPD_CLK, -1, PIN_EPD_MOSI, PIN_EPD_CS);
  display.epd2.selectSPI(SPI, SPISettings(4000000, MSBFIRST, SPI_MODE0));
  display.init(115200, true, 2, false);
  display.setRotation(0);
  displayReady = true;
}

static void displayOff() {
  if (displayReady) {
    display.hibernate();
    displayReady = false;
  }
}

static void drawFrame() {
  displayOn();
  uint32_t t0 = millis();
  display.setFullWindow();
  display.fillScreen(GxEPD_WHITE);
  display.drawBitmap(0, 0, frame, W, H, GxEPD_BLACK);  // bit 1 = preto, igual ao .bin
  display.display(false);                              // refresh completo, sem fantasma
  LOG("Display: refresh em %lu ms\n", millis() - t0);
}

static const char *WIFI_HINT = "Para configurar o Wi-Fi: segure EXIT e aperte RESET.";

static void drawMessage(const char *title, const char *detail, const char *hint = nullptr) {
  displayOn();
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
  displayOn();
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
  REVALIDATE,       // timer: GET condicional (If-None-Match)
  FORCE_DOWNLOAD,   // clique longo: ignora cache e ETag, fura o CDN, sempre redesenha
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
    if (fetchFrame("", true, newEtag) == FETCH_NEW) {
      writeCache(id, newEtag);
      markChecked(id);
      drawFrame();  // sempre redesenha: o refresh é a confirmação do clique longo
      rememberShown(id);
      return;
    }
  }
  // Falhou: avisa por 3 s e volta para a última cópia boa, se houver.
  if (!hasCreds) drawMessage("Falha ao atualizar", "Wi-Fi nao configurado.", WIFI_HINT);
  else drawMessage("Falha ao atualizar", wifiOk ? "O servidor nao respondeu." : "Sem Wi-Fi.",
                   wifiOk ? nullptr : WIFI_HINT);
  delay(3000);
  if (readCache(id)) {
    drawFrame();
    rememberShown(id);
  } else {
    prefs.putInt("shown", -1);
  }
}

// Garante que o painel mostra (pico, tela) atuais.
//   force: redesenha mesmo se o painel já mostra exatamente esse conteúdo.
static void showCurrent(ShowMode mode, bool force) {
  if (mode == FORCE_DOWNLOAD) return forceRefresh();

  const int id = frameId();
  bool have = readCache(id);
  uint32_t checked = prefs.getUInt(key('t', id).c_str(), 0);
  bool fresh = have && timeValid() && (time_t)checked >= lastSlot(time(nullptr));

  if (mode == REVALIDATE || !fresh) {
    if (ensureWifi()) {
      String etag = have ? prefs.getString(key('e', id).c_str(), "") : "";
      String newEtag;
      switch (fetchFrame(etag, false, newEtag)) {
        case FETCH_NEW:
          writeCache(id, newEtag);
          markChecked(id);
          have = true;
          break;
        case FETCH_NOT_MODIFIED:
          markChecked(id);
          break;
        case FETCH_ERROR:
          have = readCache(id);  // o download pode ter sujado o buffer
          break;
      }
    }
  } else {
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
  if (!force && shownId == id && prefs.getUInt("shown_crc", 0) == crc32(frame, FRAME_BYTES)) {
    LOG("Tela igual a que esta no painel: sem refresh\n");
    return;
  }
  drawFrame();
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
  uint32_t sleepS = secondsToNextSlot(afterTimer ? MIN_GAP_AFTER_TIMER_S : MIN_GAP_AFTER_BUTTON_S);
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
      showCurrent(REVALIDATE, false);  // GET condicional; 304 não toca no painel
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
