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
#include <GxEPD2_BW.h>
#pragma GCC diagnostic pop

#include <qrcode.h>  // gerador de QR do ESP-IDF (espressif/qrcode)

#include "fonts_ui.h"  // Barlow Condensed (hora) e Inter (data/status), como nas telas
#include "clock_mode.h"
#include "freshness.h"
#include "panel_config.h"
#include "rotation.h"
#include "wifi_portal.h"

// Opcional: o jeito normal é configurar o Wi-Fi pelo celular (portal). Se existir, o
// secrets.h só serve de rede padrão enquanto nada foi salvo pelo portal.
#if __has_include("secrets.h")
#include "secrets.h"
#endif

// ---------------------------------------------------------------- configuração

static const char *BASE_URL = "https://fpsainz.github.io/surf_fetch";
// Os 2 picos vêm da página de configuração no celular (panel_config.h); o padrão é
// Quebra-Mar e Morro do Maluf. O clique troca entre eles.
constexpr int N_SPOTS = 2;
static PanelConfig panel;
static const char *SCREENS[] = {"forecast.bin", "forecast_14d.bin", "weather.bin"};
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
// Troca automática das telas (5h30..21h59, a cada 10/20/30/60 min escolhidos no celular;
// à noite fica a Surf hoje): regras em rotation.h. Cada troca é um full refresh (que também
// conta como a limpeza anti-ghosting de 60 min).

// Área reservada no canto superior direito de forecast.bin e forecast_14d.bin (x=576..792,
// y=0..48): o Python a deixa em branco e o firmware desenha hora, data, Wi-Fi e bateria
// em preto sobre branco.
// Alinhada em múltiplo de 8 px (576 = 72*8, largura 216 = 27*8) para o controlador SSD1683.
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
constexpr uint32_t PREFETCH_BUDGET_MS = 20000;   // conferência das outras telas, no total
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

// Bateria (LiPo 3.7 V): a placa não liga o BAT a nenhum GPIO. Opcional: divisor de
// 2 x 100 kΩ entre o ponto BAT, o IO9 (ADC1_CH8, funciona com o Wi-Fi ligado) e o GND.
// Sem o divisor, o firmware detecta o pino solto e não desenha o ícone.
constexpr int PIN_BAT_ADC = 9;
constexpr float BAT_DIVIDER = 2.0f;  // (R_cima + R_baixo) / R_baixo
// Bateria crítica (~3,45 V em repouso): o pico de corrente do Wi-Fi (~350 mA) derrubaria a
// tensão abaixo do brownout, o chip reiniciaria e o relógio pararia até o próximo horário.
// Abaixo disso não liga o rádio; o relógio continua pelo RTC e o canto mostra "Falha".
constexpr int8_t BATT_CRITICAL_PCT = 2;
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
static uint64_t stuckButtons = 0;            // bits de GPIO presos em LOW (S3: até GPIO 48)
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
  SYNC_BUSY = 3,    // transitório, só na tela: Wi-Fi ligando / baixando agora (nunca na NVS)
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
  int8_t batt;        // bateria em %, -1 sem divisor no IO9
};

// O que está desenhado no canto de status do painel (relógio na tela 1, faixa nas outras).
RTC_DATA_ATTR static ClockStamp rtcLastClock = {false, 0, 0, 0, 0, 0, SYNC_NONE, false, 0, 0, -1};
RTC_DATA_ATTR static time_t rtcLastFullTs = 0;      // timestamp do último full refresh
RTC_DATA_ATTR static int32_t rtcFullFrameId = -1;   // frameId fisicamente no painel
RTC_DATA_ATTR static uint32_t rtcFullCrc = 0;       // CRC32 do .bin fisicamente no painel
RTC_DATA_ATTR static time_t rtcLastSyncFailTs = 0;  // backoff: Wi-Fi, TLS ou HTTP falhou
RTC_DATA_ATTR static uint8_t rtcGuardTrips = 0;     // sonos forçados pelo guarda seguidos
RTC_DATA_ATTR static int32_t rtcTurnKey = -1;       // última troca da rotação aplicada

#define LOG(...) Serial.printf(__VA_ARGS__)

// As três telas (forecast.bin, forecast_14d.bin e weather.bin) deixam a área do relógio
// (x=576..792, y=0..48) em branco. A função fica para uma tela futura sem relógio.
static bool isClockScreen() { return true; }

struct Rect { int16_t x, y, w, h; };
static Rect overlayRect() { return Rect{CLOCK_X, CLOCK_Y, CLOCK_W, CLOCK_H}; }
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

// ---------------------------------------------------------------- bateria

// Curva de descarga típica de LiPo em repouso (V -> %), interpolada.
static int8_t lipoPercent(float v) {
  static const float V[] = {3.30f, 3.50f, 3.60f, 3.70f, 3.80f, 3.90f, 4.00f, 4.10f, 4.20f};
  static const float P[] = {0, 3, 8, 20, 42, 62, 79, 90, 100};
  if (v <= V[0]) return 0;
  for (int i = 1; i < 9; i++)
    if (v <= V[i]) return (int8_t)(P[i - 1] + (P[i] - P[i - 1]) * (v - V[i - 1]) / (V[i] - V[i - 1]) + 0.5f);
  return 100;
}

// Lê uma vez por ciclo, antes do Wi-Fi (o rádio derruba a tensão). -1 = sem divisor:
// com o pull-down interno ligado, um pino solto cai a ~0 V; com 2 x 100 kΩ no BAT ele
// continua acima de ~0.7 V.
static int8_t batteryPercent() {
  static int8_t cached = -2;
  if (cached != -2) return cached;
  analogReadMilliVolts(PIN_BAT_ADC);  // configura o pino como ADC
  gpio_pulldown_en((gpio_num_t)PIN_BAT_ADC);
  delay(3);
  uint32_t probe = analogReadMilliVolts(PIN_BAT_ADC);
  gpio_pulldown_dis((gpio_num_t)PIN_BAT_ADC);
  if (probe < 300) {
    LOG("Bateria: sem divisor no IO%d (%lu mV com pull-down)\n", PIN_BAT_ADC, (unsigned long)probe);
    return cached = -1;
  }
  delay(3);
  uint32_t sum = 0;
  for (int i = 0; i < 16; i++) sum += analogReadMilliVolts(PIN_BAT_ADC);
  float v = sum / 16.0f / 1000.0f * BAT_DIVIDER;
  cached = lipoPercent(v);
  LOG("Bateria: %.2f V, %d%%\n", v, cached);
  return cached;
}

// -1 (sem divisor) nunca é crítica: sem medida, o firmware segue como sempre.
static bool battCritical() {
  const int8_t b = batteryPercent();
  return b >= 0 && b <= BATT_CRITICAL_PCT;
}

// 0..4 barras: o ícone só muda (e só pede refresh) quando cruza um degrau.
static int battBars(int8_t pct) {
  if (pct < 0) return -1;
  return pct >= 88 ? 4 : pct >= 63 ? 3 : pct >= 38 ? 2 : pct >= 13 ? 1 : 0;
}

static ClockStamp currentClock() {
  ClockStamp c = {false, 0, 0, 0, 0, 0, SYNC_NONE, false, 0, 0, -1};
  c.batt = batteryPercent();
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

// O canto de status mudou? Fora da tela do relógio, hora e data não aparecem.
static bool clockChanged(const ClockStamp &a, const ClockStamp &b) {
  if (a.syncState != b.syncState || a.syncTimeValid != b.syncTimeValid) return true;
  if (a.syncTimeValid && (a.syncHour != b.syncHour || a.syncMin != b.syncMin)) return true;
  if (battBars(a.batt) != battBars(b.batt)) return true;
  if (!isClockScreen()) return false;
  if (a.valid != b.valid) return true;
  if (!a.valid) return false;
  if (panel.clock == NO_CLOCK)  // sem relógio: só a data aparece
    return a.mday != b.mday || a.mon != b.mon || a.wday != b.wday;
  return a.hour != b.hour || a.min != b.min || a.mday != b.mday || a.mon != b.mon || a.wday != b.wday;
}

// Segundos até o próximo minuto em que a placa precisa acordar: o relógio do canto e as
// trocas de tela (clock_mode.h, conforme o modo escolhido no celular) ou uma busca (HH:25
// das horas de publicação). As novas checagens de HH:40/HH:55 são somadas em goToSleep().
static uint32_t secondsToNextWake() {
  if (!timeValid()) return FALLBACK_SLEEP_S;
  time_t now = time(nullptr);
  time_t t = now - (now % 60) + 60;  // próxima virada de minuto (o fuso é de horas inteiras)
  for (int i = 0; i < 24 * 60; i++, t += 60) {
    struct tm lt;
    localtime_r(&t, &lt);
    if (clockmode::wantsWake(lt.tm_hour, lt.tm_min, panel.clock, panel.nightEvery5, panel.everyMin) ||
        (lt.tm_min == WAKE_MINUTE && isUpdateHour(t)))
      return (uint32_t)(t - now);
  }
  return FALLBACK_SLEEP_S;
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
      enterDeepSleep(clock ? secondsToNextWake() : secondsToNextSlot(MIN_GAP_AFTER_TIMER_S));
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

static void wifiOff();

// retry: tenta de novo mesmo se já falhou neste ciclo (clique longo).
// Rede aberta (senha salva vazia): nullptr, como o portal faz ao testar a rede.
static const char *wifiPass() { return creds.pass.length() ? creds.pass.c_str() : nullptr; }

static bool ensureWifi(bool retry = false) {
  if (wifiOk && WiFi.status() == WL_CONNECTED) return true;
  if (wifiOk) {  // conectou neste ciclo e caiu (ex.: na janela de cliques)
    LOG("Wi-Fi: conexao caiu\n");
    wifiOff();
  }
  if (!hasCreds) return false;
  if (wifiTried && !retry) return false;
  wifiTried = true;
  if (battCritical()) {
    LOG("Bateria critica (%d%%): sem Wi-Fi, so o relogio\n", batteryPercent());
    return false;
  }
  uint32_t t0 = millis();
  WiFi.persistent(false);
  WiFi.mode(WIFI_STA);
  if (rtcChannel > 0) {
    WiFi.begin(creds.ssid.c_str(), wifiPass(), rtcChannel, rtcBssid, true);
    wifiOk = waitWifi(WIFI_FAST_TIMEOUT_MS);
    if (!wifiOk) {
      WiFi.disconnect();
      rtcChannel = 0;
    }
  }
  if (!wifiOk) {
    WiFi.begin(creds.ssid.c_str(), wifiPass());
    wifiOk = waitWifi(WIFI_TIMEOUT_MS);
  }
  if (!wifiOk) {
    // status: 1 = rede não encontrada, 4 = conexão recusada (senha?), 6 = desconectado
    // O nome da rede não vai para o log: o log serial costuma ser copiado para fora.
    LOG("Wi-Fi: falhou (%lu ms, status %d)\n", millis() - t0, (int)WiFi.status());
    WiFi.disconnect(true);
    WiFi.mode(WIFI_OFF);
    return false;
  }
  // BSSID() devolve nullptr se a associação cair logo depois de conectar: sem ele, a
  // próxima conexão faz a varredura completa em vez de travar o chip.
  const uint8_t *bssid = WiFi.BSSID();
  if (bssid) {
    rtcChannel = WiFi.channel();
    memcpy(rtcBssid, bssid, 6);
  } else {
    rtcChannel = 0;
  }
  LOG("Wi-Fi: ok em %lu ms, RSSI %d dBm\n", millis() - t0, WiFi.RSSI());
  const int rssi = WiFi.RSSI();  // para o diagnóstico do portal
  if (rssi < 0 && abs(rssi - prefs.getChar("rssi", 0)) >= 3) prefs.putChar("rssi", (int8_t)rssi);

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

// GET da tela `screen` do pico `spot` (0 ou 1). FETCH_NEW: `frame` recebeu os 26 928 bytes e `etagOut` o novo
// ETag. FETCH_NOT_MODIFIED: `frame` não é tocado. FETCH_ERROR: `frame` pode estar sujo.
// `lastModOut`: Last-Modified da resposta em unix time, 0 se não veio (o Pages não o
// manda no 304; quem chama mantém o valor guardado com o cache).
// etag vazio = GET incondicional. bypassCdn: query única para furar o cache de ~10 min
// do CDN do Pages (o arquivo servido é o mesmo; a query é ignorada pelo GitHub).
static FetchResult fetchFrame(int spot, int screen, const String &etag, bool bypassCdn, String &etagOut,
                              uint32_t &lastModOut) {
  String url = String(BASE_URL) + "/" + panel.spot[spot] + "/" + SCREENS[screen];
  if (bypassCdn) url += "?t=" + String((uint32_t)time(nullptr)) + String(millis());
  // Valida a cadeia TLS e o nome do servidor com o pacote de CAs da Mozilla embutido no
  // core (~70 KB de flash): sem fixar um CA que o GitHub possa trocar, e sem aceitar um
  // servidor falso na rede (que poria qualquer imagem na tela). O mbedTLS do core não
  // confere as datas do certificado, então funciona mesmo antes do NTP.
  WiFiClientSecure client;
  client.useBuiltinCACertBundle();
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
  // rename() do LittleFS substitui o destino de forma atômica: uma queda de energia deixa
  // a cópia antiga ou a nova, nunca nenhuma.
  if (ok) ok = LittleFS.rename(tmp, cachePath(id));
  if (ok && etag.length()) prefs.putString(key('e', id).c_str(), etag);
  if (!ok) {
    LittleFS.remove(tmp);  // não deixa ~27 KB presos na flash
    LOG("Cache: falha ao gravar %s\n", cachePath(id).c_str());
  }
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

// Bateria 16x9 + polo 2x4, com 0..4 barras. Termina em xRight.
static void drawBatteryIcon(int16_t xRight, int16_t y, uint16_t color, int8_t pct) {
  int bars = battBars(pct);
  if (bars < 0) return;
  int16_t x = xRight - 18;
  display.drawRect(x, y, 16, 9, color);
  display.fillRect(x + 16, y + 2, 2, 5, color);
  for (int i = 0; i < bars; i++) display.fillRect(x + 2 + i * 3, y + 2, 2, 5, color);
}

// Texto do status da última tentativa real (NVS), ou "Baixando" enquanto o Wi-Fi liga e
// o GET roda. `roomy`: o canto do relógio tem espaço para a hora da falha.
static void syncText(const ClockStamp &c, bool roomy, char *buf, size_t n) {
  if (c.syncState == SYNC_BUSY) {
    snprintf(buf, n, roomy ? "Baixando..." : "Baixando");
  } else if (c.syncState == SYNC_OK) {
    if (c.syncTimeValid) snprintf(buf, n, "%02u:%02u", (unsigned)c.syncHour, (unsigned)c.syncMin);
    else buf[0] = '\0';
  } else if (c.syncState == SYNC_FAILED) {
    if (roomy && c.syncTimeValid)
      snprintf(buf, n, "Falha %02u:%02u", (unsigned)c.syncHour, (unsigned)c.syncMin);
    else snprintf(buf, n, "Falha");
  } else {
    snprintf(buf, n, "Offline");
  }
}

// Largura de `s` na fonte atual (avanço, não só a caixa da tinta).
static int16_t textAdvance(const char *s) {
  int16_t x1 = 0, y1 = 0;
  uint16_t w = 0, h = 0;
  display.getTextBounds(s, 0, 0, &x1, &y1, &w, &h);
  return (int16_t)(x1 + w);
}

// Ícone de Wi-Fi + texto (Inter 12 px) + bateria, alinhados à direita em xRight, com a
// linha de base do texto em `base`. Devolve o x onde a linha começa.
static int16_t drawSyncStatus(int16_t xRight, int16_t base, uint16_t color, const ClockStamp &c,
                              bool roomy) {
  const bool radioOk = c.syncState == SYNC_OK || c.syncState == SYNC_BUSY;
  const bool batt = (c.syncState != SYNC_BUSY || roomy) && battBars(c.batt) >= 0;
  char buf[16];
  syncText(c, roomy, buf, sizeof(buf));
  display.setFont(&InterSemi12);
  display.setTextColor(color);
  const int16_t tw = buf[0] ? textAdvance(buf) : 0;
  const int16_t w = 16 + (tw ? 4 + tw : 0) + (batt ? 5 + 18 : 0);
  const int16_t x = xRight - w;
  display.drawBitmap(x, base - 10, radioOk ? WIFI_OK_BMP : WIFI_OFF_BMP, 16, 12, color);
  if (tw) {
    display.setCursor(x + 20, base);
    display.print(buf);
  }
  if (batt) drawBatteryIcon(xRight, base - 9, color, c.batt);
  return x;
}

// Hora, data e status da última sincronização na área reservada (x=576..792, y=0..48),
// preto sobre branco: a hora grande à esquerda, data e status empilhados à direita,
// tudo alinhado pela margem direita das telas (x=776), como no layout do Python.
static void drawClockOverlay(const ClockStamp &c) {
  static const char *DOW_STR[] = {"dom", "seg", "ter", "qua", "qui", "sex", "sab"};  // fonte ASCII
  display.fillRect(CLOCK_X, CLOCK_Y, CLOCK_W, CLOCK_H, GxEPD_WHITE);
  display.setTextColor(GxEPD_BLACK);
  display.setTextWrap(false);
  const int16_t right = CLOCK_X + CLOCK_W - 16;  // 776

  // 1. Data em cima, à direita (Inter 12 px)
  char dateBuf[16];
  if (c.valid)
    snprintf(dateBuf, sizeof(dateBuf), "%s %02u/%02u", DOW_STR[c.wday % 7],
             (unsigned)c.mday, (unsigned)c.mon);
  else
    snprintf(dateBuf, sizeof(dateBuf), "sem hora");
  display.setFont(&InterSemi12);
  const int16_t dw = textAdvance(dateBuf);
  display.setCursor(right - dw, CLOCK_Y + 21);
  display.print(dateBuf);

  // 2. Wi-Fi + hora do sync + bateria embaixo, à direita
  const int16_t sx = drawSyncStatus(right, CLOCK_Y + 38, GxEPD_BLACK, c, true);

  // 3. Hora grande (Barlow Condensed 34 px), 10 px à esquerda da coluna data/status.
  //    Sem relógio (escolha no celular): o canto fica só com a data e o status.
  if (panel.clock == NO_CLOCK) return;
  char hm[12];  // "HH:MM" + folga: evita -Wformat-truncation com unsigned de 32 bits
  if (c.valid) snprintf(hm, sizeof(hm), "%02u:%02u", (unsigned)c.hour, (unsigned)c.min);
  else snprintf(hm, sizeof(hm), "--:--");
  display.setFont(&BarlowClock34);
  display.setTextColor(GxEPD_BLACK);
  const int16_t colLeft = min<int16_t>(right - dw, sx);
  int16_t hx = colLeft - 10 - textAdvance(hm);
  if (hx < CLOCK_X + 2) hx = CLOCK_X + 2;
  display.setCursor(hx, CLOCK_Y + 38);
  display.print(hm);
}

static void drawOverlay(const ClockStamp &c) { drawClockOverlay(c); }

// O painel mostra exatamente este .bin (com o canto de status de rtcLastClock)?
// rtcFullFrameId = -1: estado desconhecido (mensagem, portal ou refresh interrompido).
static bool panelShows(int id, uint32_t crc) { return rtcFullFrameId == id && rtcFullCrc == crc; }

// Full refresh completo (792x272): elimina qualquer ghosting acumulado. stamp: canto de
// status a desenhar (nullptr = o estado atual).
static void drawFrameFull(const ClockStamp *stamp = nullptr) {
  displayOn(true);
  uint32_t t0 = millis();
  ClockStamp clk = stamp ? *stamp : currentClock();
  display.setFullWindow();
  display.fillScreen(GxEPD_WHITE);
  display.drawBitmap(0, 0, frame, W, H, GxEPD_BLACK);  // bit 1 = preto, igual ao .bin
  drawOverlay(clk);
  rtcFullFrameId = -1;                                 // vidro em transição
  display.display(false);                              // refresh completo, sem fantasma
  LOG("Display: full refresh em %lu ms\n", millis() - t0);
  rtcLastClock = clk;
  rtcLastFullTs = timeValid() ? time(nullptr) : 0;
  rtcFullFrameId = frameId();
  rtcFullCrc = crc32(frame, FRAME_BYTES);
}

// Partial refresh só do canto de status (relógio na tela 1, faixa nas outras), sem piscar
// o resto da tela. Como o deep sleep corta PIN_EPD_PWR (apagando a RAM 0x26/0x24 do
// SSD1683), quando o painel estava desligado restauramos `frame + canto anterior` em 0x26
// via nextPageToPrevious() e desenhamos o canto novo em 0x24: o refresh diferencial só
// move os pixels que mudaram. Só vale se o painel mostra mesmo o .bin atual.
static void drawOverlayPartial(const ClockStamp &next) {
  const int id = frameId();
  if (rtcFullFrameId != id) return;
  uint32_t t0 = millis();
  const Rect r = overlayRect();
  if (!displayReady) {
    if (!readCache(id) || crc32(frame, FRAME_BYTES) != rtcFullCrc) {
      LOG("Partial: cache diferente do painel, sem refresh parcial\n");
      return;
    }
    displayOn(false);  // initial=false: não faz limpeza cheia ao acordar do deep sleep
    display.setFullWindow();
    display.fillScreen(GxEPD_WHITE);
    display.drawBitmap(0, 0, frame, W, H, GxEPD_BLACK);
    drawOverlay(rtcLastClock);
    display.nextPageToPrevious();  // sincroniza RAM 0x26 com o que está fisicamente no vidro
    drawOverlay(next);             // altera só o canto de status
    // Durante o refresh o vidro fica num estado intermediário: se o guarda forçar o sono
    // agora, o próximo ciclo vê o estado desconhecido e faz um full refresh em vez de um
    // parcial diferencial sobre uma imagem que não é a real.
    rtcFullFrameId = -1;
    display.display(true);         // refresh diferencial parcial (~450 ms)
  } else {
    drawOverlay(next);
    rtcFullFrameId = -1;           // idem
    display.displayWindow(r.x, r.y, r.w, r.h);
  }
  rtcLastClock = next;
  rtcFullFrameId = id;             // concluído
  LOG("Display: partial refresh do status (%02u:%02u, sync %u) em %lu ms\n", (unsigned)next.hour,
      (unsigned)next.min, (unsigned)next.syncState, millis() - t0);
}

static const char *WIFI_HINT = "Para configurar o Wi-Fi: segure EXIT e aperte RESET.";

static void drawMessage(const char *title, const char *detail, const char *hint = nullptr) {
  displayOn(true);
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
  display.printf("%s / %s", panel.spot[spotIdx].c_str(), SCREENS[screenIdx]);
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
  CLOCK_TICK,       // timer de 1 min (telas com relógio): partial no relógio; Wi-Fi só em slot vencido
  REVALIDATE,       // boot / timer em outras telas: GET condicional (If-None-Match)
  FORCE_DOWNLOAD,   // clique longo: ignora cache e ETag, fura o CDN, sempre redesenha (full)
};

static void rememberShown(int id) {
  prefs.putInt("shown", id);
  prefs.putUInt("shown_crc", crc32(frame, FRAME_BYTES));
}

// Vai ligar o Wi-Fi: mostra "Baixando" no canto de status antes, para quem olha a tela
// saber que a atualização está em curso. Painel já com este .bin: só o canto (parcial).
// Interativo e com o .bin ainda fora do painel: desenha o cache com "Baixando" já (o GET
// vem depois). Sem cache: uma mensagem. Devolve true se o painel passou a mostrar o .bin.
static bool showBusy(bool have, bool interactive) {
  if (!hasCreds || wifiTried) return false;  // ensureWifi() não vai tentar, ou já tentou
  ClockStamp busy = currentClock();
  busy.syncState = SYNC_BUSY;
  const int id = frameId();
  if (have && panelShows(id, crc32(frame, FRAME_BYTES))) {
    drawOverlayPartial(busy);
    return false;
  }
  if (!interactive) return false;
  if (have) {
    drawFrameFull(&busy);
    rememberShown(id);
    return true;
  }
  drawMessage("Baixando a tela", "Conectando ao Wi-Fi...");
  return false;
}

// Clique longo: baixa a versão mais recente da tela atual, sem cache nem ETag.
static void forceRefresh() {
  const int id = frameId();
  LOG("Clique longo: download forcado de %s/%s\n", panel.spot[spotIdx].c_str(), SCREENS[screenIdx]);
  if (readCache(id) && panelShows(id, crc32(frame, FRAME_BYTES))) {
    ClockStamp busy = currentClock();
    busy.syncState = SYNC_BUSY;
    drawOverlayPartial(busy);
  }
  touchDeadline();  // o clique longo é uma interação: Wi-Fi + GET têm o orçamento inteiro
  if (ensureWifi(true)) {
    String newEtag;
    uint32_t lastMod = 0;
    if (fetchFrame(spotIdx, screenIdx, "", true, newEtag, lastMod) == FETCH_NEW) {
      writeCache(id, newEtag);
      markChecked(id, lastMod, true);
      recordSyncResult(true);
      drawFrameFull();  // sempre redesenha completo: confirma o clique longo e limpa ghosting
      rememberShown(id);
      return;
    }
  }
  recordSyncResult(false);
  // Falhou: avisa por 3 s e volta para a última cópia boa, se houver. Prazo renovado: a
  // rede pode ter gasto ~40 s, e o guarda não deve cortar a volta para a tela boa.
  touchDeadline();
  if (!hasCreds) drawMessage("Falha ao atualizar", "Wi-Fi nao configurado.", WIFI_HINT);
  else if (battCritical()) drawMessage("Bateria fraca", "Carregue a bateria para baixar a tela.");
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

// Com o Wi-Fi já ligado neste ciclo, confere também as outras 5 telas (as 3 dos 2 picos)
// que estão vencidas (GET condicional, ~1 s cada). Assim a troca automática e o clique que
// muda de pico usam o cache, sem ligar o rádio de novo. Usa o buffer `frame` e, no fim,
// devolve a ele a tela atual. Uma falha aqui não é falha de sync: a tela será conferida
// quando aparecer.
// Para na primeira falha (rede ou servidor ruim: as outras também falhariam) e não passa
// de PREFETCH_BUDGET_MS, para não manter o rádio ligado ~1 min com o Pages lento.
static void prefetchOthers() {
  if (!wifiOk || WiFi.status() != WL_CONNECTED || !timeValid()) return;
  const uint32_t t0 = millis();
  for (int id = 0; id < N_SPOTS * N_SCREENS; id++) {
    if (id == frameId()) continue;
    if (millis() - t0 > PREFETCH_BUDGET_MS || WiFi.status() != WL_CONNECTED) {
      LOG("Prefetch: interrompido (%lu ms)\n", (unsigned long)(millis() - t0));
      break;
    }
    const int sp = id / N_SCREENS, s = id % N_SCREENS;
    time_t now = time(nullptr);
    bool have = readCache(id);
    time_t due = checkDue(id, now);
    if (have && (due == 0 || due > now)) continue;  // em dia
    touchDeadline();
    String etag = have ? prefs.getString(key('e', id).c_str(), "") : "";
    String newEtag;
    uint32_t lastMod = 0;
    switch (fetchFrame(sp, s, etag, false, newEtag, lastMod)) {
      case FETCH_NEW:
        writeCache(id, newEtag);
        markChecked(id, lastMod, true);
        break;
      case FETCH_NOT_MODIFIED:
        markChecked(id, lastMod, false);
        break;
      case FETCH_ERROR:
        id = N_SPOTS * N_SCREENS;  // sai do laço
        break;
    }
  }
  readCache(frameId());
  touchDeadline();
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
    const bool interactive = mode == USE_FRESH_CACHE || (mode == REVALIDATE && force);
    if (showBusy(have, interactive)) force = false;  // o cache já está no painel
    // Conta como falha real: uma tentativa agora, ou um Wi-Fi que estava ligado neste
    // ciclo e caiu (wifiOk ainda true). Não conta o Wi-Fi que já falhou neste ciclo.
    const bool attempt = hasCreds && (!wifiTried || wifiOk);
    if (ensureWifi()) {
      String etag = have ? prefs.getString(key('e', id).c_str(), "") : "";
      String newEtag;
      uint32_t lastMod = 0;
      const FetchResult got = fetchFrame(spotIdx, screenIdx, etag, false, newEtag, lastMod);
      switch (got) {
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
      // Com o servidor ou a rede falhando, as outras telas falhariam do mesmo jeito.
      if (got != FETCH_ERROR) prefetchOthers();
    } else if (attempt || !hasCreds) {
      // Só uma tentativa real conta como falha: o Wi-Fi que já falhou neste ciclo (outro
      // clique na janela interativa) não renova a hora da "Falha" nem estica o backoff.
      recordSyncResult(false);
    }
  } else if (mode != CLOCK_TICK) {
    LOG("Cache em dia para %s/%s, sem Wi-Fi\n", panel.spot[spotIdx].c_str(), SCREENS[screenIdx]);
  }

  int shownId = prefs.getInt("shown", -1);
  if (!have) {
    if (force || shownId != id) {
      if (!hasCreds)
        drawMessage("Wi-Fi nao configurado", "Sem rede salva e sem copia em cache.", WIFI_HINT);
      else if (battCritical())
        drawMessage("Bateria fraca", "Sem copia em cache. Carregue a bateria para baixar a tela.");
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
    // Ao ligar, o primeiro full refresh vem antes do NTP e fica sem hora (rtcLastFullTs = 0).
    // Com a hora certa, a contagem dos 60 min começa agora, em vez de piscar a tela de novo.
    if (timeValid() && rtcLastFullTs == 0 && panelShows(id, curCrc)) rtcLastFullTs = now;
    // Um canto desenhado sem hora ("--:--") também é um estado conhecido do vidro: o parcial
    // restaura exatamente ele (drawOverlay(rtcLastClock)) e desenha a hora certa.
    bool rtcOutOfSync = !panelShows(id, curCrc);
    // Sem relógio quase não há parciais: a limpeza de 60 min não é necessária.
    bool hourlyFullDue = !timeValid() || rtcLastFullTs == 0 ||
                         (panel.clock != NO_CLOCK &&
                          now - rtcLastFullTs >= (time_t)FULL_REFRESH_INTERVAL_S);

    if (force || fetchedNew || contentChanged || rtcOutOfSync || hourlyFullDue) {
      if (hourlyFullDue && !force && !fetchedNew && !contentChanged && !rtcOutOfSync) {
        LOG("Limpeza periodica de 60 min (full refresh)\n");
      }
      drawFrameFull();
      rememberShown(id);
      return;
    }
    if (clockChanged(rtcLastClock, clk)) {
      drawOverlayPartial(clk);
    } else {
      LOG("Relogio e tela inalterados: sem refresh\n");
    }
    return;
  }

  if (!force && !contentChanged) {
    ClockStamp st = currentClock();
    if (panelShows(id, curCrc) && clockChanged(rtcLastClock, st)) drawOverlayPartial(st);
    else LOG("Tela igual a que esta no painel: sem refresh\n");
    return;
  }
  drawFrameFull();
  rememberShown(id);
}

// ---------------------------------------------------------------- picos e rotação

// Cada pico ocupa uma "vaga" do cache (ids 0..2 e 3..5). Se o pico de uma vaga mudou no
// celular, as cópias e os ETags dela são do pico antigo: apaga, para não mostrar o pico
// errado nem receber um 304 de um arquivo que não está aqui.
static void syncCacheSlots() {
  for (int sp = 0; sp < N_SPOTS; sp++) {
    String k = "cs" + String(sp);
    // Firmware anterior (sem esta marca): as vagas eram sempre Quebra-Mar e Maluf.
    String had = prefs.getString(k.c_str(), PanelConfig().spot[sp]);
    if (had == panel.spot[sp]) {
      if (!prefs.isKey(k.c_str())) prefs.putString(k.c_str(), had);
      continue;
    }
    for (int s = 0; s < N_SCREENS; s++) {
      const int id = sp * N_SCREENS + s;
      LittleFS.remove(cachePath(id));
      for (char c : {'e', 't', 'm'})
        if (prefs.isKey(key(c, id).c_str())) prefs.remove(key(c, id).c_str());
      if (prefs.getInt("shown", -1) == id) prefs.putInt("shown", -1);
    }
    prefs.putString(k.c_str(), panel.spot[sp]);
    LOG("Pico %d agora e %s: cache dessa vaga apagado\n", sp + 1, panel.spot[sp].c_str());
  }
}

// Acordou pelo timer: se a troca em vigor mudou desde a última aplicada, passa para a tela
// dela. Pela chave (dia + número da troca), e não pelo minuto exato: um despertar atrasado
// (RTC) ou uma janela de cliques na virada não perdem a troca. Um clique continua valendo
// até a próxima troca, porque a chave só muda nela.
static void applyRotation() {
  if (!timeValid()) return;
  time_t now = time(nullptr);
  struct tm lt, day;
  localtime_r(&now, &lt);
  time_t dayStart = now - rotation::DAY_START_MIN * 60;  // o "dia" da rotação começa às 5h30
  localtime_r(&dayStart, &day);
  const int turn = rotation::turnKey(lt.tm_hour, lt.tm_min, panel.everyMin);
  const int32_t key = ((day.tm_year % 100) * 366 + day.tm_yday) * 20000 + turn;
  if (key == rtcTurnKey) return;
  const bool first = rtcTurnKey < 0;  // ligou agora: só começa a contar
  rtcTurnKey = key;
  if (first) return;
  int s = rotation::screenOfKey(turn, N_SCREENS);
  if (s == screenIdx) return;
  screenIdx = s;
  prefs.putUChar("screen", screenIdx);
  LOG("Rotacao: %s / %s\n", panel.spot[spotIdx].c_str(), SCREENS[screenIdx]);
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
  LOG("Agora: %s / %s\n", panel.spot[spotIdx].c_str(), SCREENS[screenIdx]);
  showCurrent(USE_FRESH_CACHE, false);
}

// Espera soltar todos os botões; os que continuam em LOW viram "presos" e são ignorados
// até subirem, para um botão travado não gerar cliques sem fim.
static void waitRelease(uint32_t timeoutMs) {
  uint32_t t0 = millis();
  for (int pin : BUTTONS) {
    while (digitalRead(pin) == LOW && millis() - t0 < timeoutMs) delay(10);
    if (digitalRead(pin) == LOW) stuckButtons |= 1ULL << pin;
  }
  delay(30);  // debounce da soltura
}

static int pollButton() {
  for (int pin : BUTTONS) {
    bool low = digitalRead(pin) == LOW;
    if (stuckButtons & (1ULL << pin)) {
      if (!low) stuckButtons &= ~(1ULL << pin);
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
        drawOverlayPartial(clk);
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
  uint32_t sleepS = timeValid() ? secondsToNextWake()
                                 : secondsToNextSlot(afterTimer ? MIN_GAP_AFTER_TIMER_S
                                                                : MIN_GAP_AFTER_BUTTON_S);
  if (timeValid()) {
    // Publicação atrasada: acorda na próxima tentativa (HH:40/HH:55) se ela vier antes.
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
// "16/12 11:28" na hora local, ou "" se a hora é desconhecida.
static String shortTime(uint32_t ts) {
  if (!ts) return "";
  time_t t = ts;
  struct tm lt;
  localtime_r(&t, &lt);
  char b[16];
  snprintf(b, sizeof b, "%02d/%02d %02d:%02d", lt.tm_mday, lt.tm_mon + 1, lt.tm_hour, lt.tm_min);
  return b;
}

// Rodapé da página de configuração: a saúde da placa sem o cabo USB.
static String portalDiagnostics() {
  static const char *MON = "JanFebMarAprMayJunJulAugSepOctNovDec";
  const char *d = __DATE__;  // "Dec 16 2026"
  char mon[4] = {d[0], d[1], d[2], 0};
  const int m = (int)((strstr(MON, mon) - MON) / 3) + 1;
  char build[24];
  snprintf(build, sizeof build, "%02d/%02d/%.4s %.5s", atoi(d + 4), m, d + 7, __TIME__);
  String out = String("Firmware de ") + build + "\n";

  const uint32_t syncTs = prefs.getUInt("sync_ts", 0);
  const uint8_t st = prefs.getUChar("sync_st", SYNC_NONE);
  out += "Última atualização: ";
  out += st == SYNC_NONE || !syncTs ? String("nenhuma ainda")
                                    : shortTime(syncTs) + (st == SYNC_OK ? " (ok)" : " (falhou)");
  out += "\n";

  const int rssi = prefs.getChar("rssi", 0);
  out += "Sinal do Wi-Fi: ";
  out += rssi < 0 ? String(rssi) + " dBm (" + (rssi >= -60 ? "bom" : rssi >= -72 ? "médio" : "fraco") + ")"
                  : String("ainda não medido");
  out += "\n";

  const int8_t b = batteryPercent();
  out += b < 0 ? String("Bateria: não medida (sem divisor no IO9)") : "Bateria: " + String(b) + "%";
  out += "\n";

  const uint8_t rs = prefs.getUChar("crash_rs", 0);
  out += "Última falha: ";
  if (!rs) {
    out += "nenhuma registrada";
  } else {
    out += rs == ESP_RST_PANIC ? "travamento" : rs == ESP_RST_BROWNOUT ? "queda de tensão" : "watchdog";
    const String when = shortTime(prefs.getUInt("crash_ts", 0));
    if (when.length()) out += " em " + when;
  }
  return out;
}

[[noreturn]] static void runPortal() {
  LOG("Abrindo o portal de configuracao do Wi-Fi\n");
  waitRelease(3000);  // quem segurou EXIT para entrar não cancela na hora
  PortalResult r = runWifiPortal({drawWifiSetup, portalTick, portalDiagnostics}, hasCreds ? creds.ssid : String());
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
    Preferences p;  // para o diagnóstico do portal: motivo e hora da última falha
    if (p.begin("surf", false)) {
      p.putUChar("crash_rs", (uint8_t)esp_reset_reason());
      p.putUInt("crash_ts", timeValid() ? (uint32_t)time(nullptr) : 0);
      p.end();
    }
    Serial.flush();
    enterDeepSleep(secondsToNextSlot(MIN_GAP_AFTER_TIMER_S));
  }
  startSafetyNet();

  esp_sleep_wakeup_cause_t cause = wakeCause();
  uint64_t wakeMask = cause == ESP_SLEEP_WAKEUP_EXT1 ? esp_sleep_get_ext1_wakeup_status() : 0;

  if (!LittleFS.begin(true)) LOG("LittleFS: falhou, seguindo sem cache\n");
  prefs.begin("surf", false);
  panel = loadPanelConfig();
  syncCacheSlots();
  spotIdx = prefs.getUChar("spot", 0) % N_SPOTS;
  screenIdx = prefs.getUChar("screen", 0) % N_SCREENS;
  hasCreds = loadCreds();
  batteryPercent();  // antes do Wi-Fi: o rádio derruba a tensão da bateria
  LOG("\nAcordou: causa %d, %s / %s, Wi-Fi %s\n", (int)cause, panel.spot[spotIdx].c_str(),
      SCREENS[screenIdx], hasCreds ? "configurado" : "(nao configurado)");

  switch (cause) {
    case ESP_SLEEP_WAKEUP_TIMER:
      if (isClockScreen()) {
        alignToMinuteBoundary();
        applyRotation();                 // troca de tela no intervalo escolhido (rotation.h)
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
      LOG("Painel: %s + %s, troca %d min, relogio %d%s\n", panel.spot[0].c_str(),
          panel.spot[1].c_str(), panel.everyMin, (int)panel.clock,
          panel.nightEvery5 ? " (noite 5 min)" : "");
      if (!hasCreds || heldSinceBoot(PIN_EXIT, PORTAL_HOLD_MS)) runPortal();
      showCurrent(REVALIDATE, true);
      touchDeadline();
      interactiveWindow();
      goToSleep(false);
      break;
  }
}

void loop() {}  // nunca chega aqui: setup() termina em deep sleep
