#include "wifi_portal.h"

#include <DNSServer.h>
#include <Preferences.h>
#include <WebServer.h>
#include <WiFi.h>
#include <esp_random.h>

#include <algorithm>
#include <vector>

namespace {

constexpr uint32_t PORTAL_IDLE_MS = 5 * 60 * 1000;  // sem nenhum acesso: desiste
constexpr uint32_t TEST_TIMEOUT_MS = 20000;
constexpr uint32_t SUCCESS_LINGER_MS = 6000;  // tempo para a página mostrar o sucesso
constexpr size_t MAX_NETWORKS = 20;
const IPAddress AP_IP(192, 168, 4, 1);

struct Net {
  String ssid;
  int32_t rssi;
  bool secure;
};

enum TestState { IDLE, TESTING, OK, FAILED };

DNSServer dns;
WebServer server(80);
std::vector<Net> nets;
String currentSsid, apSsid, apPass;
TestState state = IDLE;
String testSsid, testPass, failReason, okIp;
uint32_t testStart = 0, okAt = 0, lastActivity = 0;

// ------------------------------------------------------------------ utilidades

String esc(const String &s) {
  String o;
  o.reserve(s.length() + 8);
  for (char c : s) {
    switch (c) {
      case '&': o += "&amp;"; break;
      case '<': o += "&lt;"; break;
      case '>': o += "&gt;"; break;
      case '"': o += "&quot;"; break;
      case '\'': o += "&#39;"; break;
      default: o += c;
    }
  }
  return o;
}

const char *bars(int32_t rssi) {
  if (rssi >= -55) return "▂▄▆█";
  if (rssi >= -65) return "▂▄▆";
  if (rssi >= -75) return "▂▄";
  return "▂";
}

void scanNetworks() {
  int n = WiFi.scanNetworks(false, false);
  nets.clear();
  for (int i = 0; i < n; i++) {
    String ssid = WiFi.SSID(i);
    if (!ssid.length()) continue;  // rede oculta: digita-se o nome à mão
    auto it = std::find_if(nets.begin(), nets.end(), [&](const Net &x) { return x.ssid == ssid; });
    if (it != nets.end()) {
      it->rssi = std::max(it->rssi, WiFi.RSSI(i));
      continue;
    }
    nets.push_back({ssid, WiFi.RSSI(i), WiFi.encryptionType(i) != WIFI_AUTH_OPEN});
  }
  WiFi.scanDelete();
  std::sort(nets.begin(), nets.end(), [](const Net &a, const Net &b) { return a.rssi > b.rssi; });
  if (nets.size() > MAX_NETWORKS) nets.resize(MAX_NETWORKS);
  Serial.printf("Portal: %u redes encontradas\n", (unsigned)nets.size());
}

String randomPassword() {
  static const char ALPHABET[] = "abcdefghjkmnpqrstuvwxyz23456789";  // sem l/1/o/0/i
  String p;
  for (int i = 0; i < 8; i++) p += ALPHABET[esp_random() % (sizeof(ALPHABET) - 1)];
  return p;
}

// ------------------------------------------------------------------ HTML

const char CSS[] PROGMEM = R"CSS(
*{box-sizing:border-box}
body{margin:0;font:16px/1.45 -apple-system,system-ui,"Segoe UI",Roboto,sans-serif;
 background:#f4f4f1;color:#111;-webkit-text-size-adjust:100%}
main{max-width:440px;margin:0 auto;padding:20px 18px 32px}
header{border-bottom:3px solid #111;padding-bottom:10px;margin-bottom:18px}
h1{font-size:22px;margin:0;letter-spacing:-.01em}
header p{margin:2px 0 0;color:#555;font-size:14px}
.card{background:#fff;border:2px solid #111;border-radius:12px;padding:16px;margin-bottom:16px}
label{display:block;font-weight:600;font-size:14px;margin:14px 0 6px}
label:first-child{margin-top:0}
select,input[type=text],input[type=password]{width:100%;font:inherit;padding:11px 12px;
 border:2px solid #111;border-radius:8px;background:#fff;color:#111}
.row{display:flex;justify-content:space-between;align-items:center;margin-top:8px;font-size:14px}
.row a{color:#111}
.chk{display:flex;gap:8px;align-items:center;font-weight:400;margin-top:10px}
button{width:100%;margin-top:18px;font:inherit;font-weight:700;padding:13px;border:0;
 border-radius:8px;background:#111;color:#fff}
.hint{color:#555;font-size:13px;margin:6px 0 0}
.msg{border-radius:10px;padding:12px 14px;margin-bottom:16px;border:2px solid #111}
.msg.err{background:#111;color:#fff}
.msg.ok{background:#fff}
.big{font-size:20px;font-weight:700;margin:0 0 4px}
.spin{display:inline-block;width:18px;height:18px;border:3px solid #ccc;border-top-color:#111;
 border-radius:50%;animation:s 1s linear infinite;vertical-align:-3px;margin-right:8px}
@keyframes s{to{transform:rotate(360deg)}}
footer{color:#777;font-size:12px;text-align:center}
)CSS";

String head(const char *title, int refreshS = 0) {
  String h = F("<!DOCTYPE html><html lang=pt-BR><head><meta charset=utf-8>"
               "<meta name=viewport content='width=device-width,initial-scale=1'>");
  if (refreshS > 0) h += "<meta http-equiv=refresh content='" + String(refreshS) + ";url=/result'>";
  h += "<title>";
  h += title;
  h += "</title><style>";
  h += FPSTR(CSS);
  h += F("</style></head><body><main><header><h1>Surf Fetch · Wi-Fi</h1>"
         "<p>Configuração da rede do painel</p></header>");
  return h;
}

String tail() {
  return F("<footer>A rede da placa desliga sozinha após 5 min sem uso.</footer></main></body></html>");
}

String form(const String &prefill) {
  String h = F("<form class=card method=post action=/save><label for=sel>Rede</label><select id=sel name=sel>");
  h += F("<option value=''>Escolha uma rede…</option>");
  for (const Net &n : nets) {
    h += "<option value=\"" + esc(n.ssid) + "\"";
    if (n.ssid == prefill) h += " selected";
    h += ">" + esc(n.ssid) + "  " + bars(n.rssi) + (n.secure ? "" : "  (aberta)") + "</option>";
  }
  h += F("</select><div class=row><span class=hint>");
  h += String(nets.size()) + (nets.size() == 1 ? " rede encontrada" : " redes encontradas");
  h += F("</span><a href=/scan>Procurar de novo</a></div>"
         "<p class=hint>O painel só enxerga redes de 2,4 GHz. Se o roteador separa as faixas, "
         "escolha a que não termina em 5G.</p>"
         "<label for=manual>Ou digite o nome (rede oculta)</label>"
         "<input type=text id=manual name=manual maxlength=32 autocapitalize=none autocorrect=off "
         "spellcheck=false placeholder='Nome da rede'>"
         "<label for=pw>Senha</label>"
         "<input type=password id=pw name=pass maxlength=63 autocomplete=off>"
         "<label class=chk><input type=checkbox "
         "onchange=\"document.getElementById('pw').type=this.checked?'text':'password'\">"
         "Mostrar senha</label>"
         "<p class=hint>Deixe em branco se a rede for aberta. A placa testa a conexão antes de salvar.</p>"
         "<button>Salvar e testar</button></form>");
  return h;
}

String currentBox() {
  if (!currentSsid.length()) return F("<p class=hint>Nenhuma rede salva ainda.</p>");
  return "<p class=hint>Rede salva hoje: <b>" + esc(currentSsid) + "</b></p>";
}

void send(const String &html) {
  server.sendHeader("Cache-Control", "no-store");
  server.send(200, "text/html; charset=utf-8", html);
}

void redirect(const String &to) {
  server.sendHeader("Location", to);
  server.sendHeader("Cache-Control", "no-store");
  server.send(302, "text/plain", "");
}

// ------------------------------------------------------------------ teste da rede

void fail(const String &why) {
  state = FAILED;
  failReason = why;
  WiFi.disconnect(false);  // só a estação; o ponto de acesso continua no ar
  Serial.printf("Portal: falhou: %s\n", why.c_str());
}

void startTest() {
  state = TESTING;
  testStart = millis();
  failReason = "";
  WiFi.disconnect(false);
  delay(100);
  if (testPass.length()) WiFi.begin(testSsid.c_str(), testPass.c_str());
  else WiFi.begin(testSsid.c_str());
  Serial.printf("Portal: testando \"%s\"\n", testSsid.c_str());
}

void pollTest() {
  if (state != TESTING) return;
  lastActivity = millis();
  wl_status_t st = WiFi.status();
  uint32_t elapsed = millis() - testStart;
  if (st == WL_CONNECTED) {
    state = OK;
    okAt = millis();
    okIp = WiFi.localIP().toString();
    saveWifiCreds({testSsid, testPass});
    Serial.printf("Portal: conectou, IP %s. Salvo.\n", okIp.c_str());
  } else if (elapsed > 4000 && st == WL_NO_SSID_AVAIL) {
    fail("Rede não encontrada. Confira o nome e se ela alcança o painel.");
  } else if (elapsed > 4000 && st == WL_CONNECT_FAILED) {
    fail("A rede recusou a conexão. Confira a senha.");
  } else if (elapsed > TEST_TIMEOUT_MS) {
    fail("Não conectou em 20 s. Confira a senha e o sinal no lugar do painel.");
  }
}

// ------------------------------------------------------------------ rotas

void handleRoot() {
  lastActivity = millis();
  if (state == TESTING || state == OK) return redirect("/result");
  send(head("Wi-Fi do painel") + currentBox() + form(currentSsid) + tail());
}

void handleScan() {
  lastActivity = millis();
  if (state != TESTING) scanNetworks();
  redirect("/");
}

void handleSave() {
  lastActivity = millis();
  if (state == TESTING || state == OK) return redirect("/result");
  String manual = server.arg("manual");
  manual.trim();
  String ssid = manual.length() ? manual : server.arg("sel");
  String pass = server.arg("pass");
  String err;
  if (!ssid.length()) err = "Escolha uma rede na lista ou digite o nome.";
  else if (ssid.length() > 32) err = "O nome da rede tem no máximo 32 caracteres.";
  else if (pass.length() && (pass.length() < 8 || pass.length() > 63))
    err = "A senha de uma rede WPA tem de 8 a 63 caracteres.";
  if (err.length()) {
    send(head("Wi-Fi do painel") + "<div class='msg err'>" + esc(err) + "</div>" + form(ssid) + tail());
    return;
  }
  testSsid = ssid;
  testPass = pass;
  startTest();
  redirect("/result");
}

void handleResult() {
  lastActivity = millis();
  switch (state) {
    case IDLE: return redirect("/");
    case TESTING:
      send(head("Testando…", 2) + "<div class='msg ok'><p class=big><span class=spin></span>Testando</p>"
           "Conectando à rede <b>" + esc(testSsid) + "</b>. Leva até 20 segundos.</div>"
           "<p class=hint>Se esta página parar de responder, o celular pode ter saído da rede da "
           "placa por um instante. Volte para a rede <b>" + esc(apSsid) + "</b> e recarregue.</p>" +
           tail());
      return;
    case OK:
      send(head("Wi-Fi configurado") + "<div class='msg ok'><p class=big>✓ Conectado</p>"
           "O painel entrou na rede <b>" + esc(testSsid) + "</b> (IP " + esc(okIp) + ") e salvou a "
           "configuração.</div><p>Em alguns segundos a placa reinicia, a rede <b>" + esc(apSsid) +
           "</b> some e a previsão aparece na tela. Pode fechar esta página.</p>" + tail());
      return;
    case FAILED:
      send(head("Wi-Fi do painel") + "<div class='msg err'><p class=big>Não deu certo</p>" +
           esc(failReason) + "</div>" + form(testSsid) + tail());
      return;
  }
}

// Qualquer outra URL (testes de portal cativo do Android, iOS, Windows…) vai para a
// página: é isso que faz o celular abrir a configuração sozinho.
void handleOther() {
  lastActivity = millis();
  redirect("http://" + AP_IP.toString() + "/");
}

void shutdown() {
  server.stop();
  dns.stop();
  WiFi.softAPdisconnect(true);
  WiFi.disconnect(true);
  WiFi.mode(WIFI_OFF);
}

}  // namespace

// ------------------------------------------------------------------ NVS

bool loadWifiCreds(WifiCreds &out) {
  Preferences p;
  if (!p.begin("wifi", true)) return false;  // namespace ainda não existe
  out.ssid = p.getString("ssid", "");
  out.pass = p.getString("pass", "");
  p.end();
  return out.ssid.length() > 0;
}

void saveWifiCreds(const WifiCreds &creds) {
  Preferences p;
  p.begin("wifi", false);
  p.putString("ssid", creds.ssid);
  p.putString("pass", creds.pass);
  p.end();
}

// ------------------------------------------------------------------ portal

PortalResult runWifiPortal(const PortalHooks &hooks, const String &current) {
  currentSsid = current;
  state = IDLE;

  WiFi.persistent(false);
  WiFi.setAutoReconnect(false);  // a estação só tenta quando o usuário pede
  WiFi.mode(WIFI_STA);
  WiFi.disconnect();
  scanNetworks();

  uint8_t mac[6];
  WiFi.macAddress(mac);
  char name[20];
  snprintf(name, sizeof(name), "SurfFetch-%02X%02X", mac[4], mac[5]);
  apSsid = name;
  apPass = randomPassword();

  WiFi.mode(WIFI_AP_STA);
  WiFi.softAPConfig(AP_IP, AP_IP, IPAddress(255, 255, 255, 0));
  WiFi.softAP(apSsid.c_str(), apPass.c_str());
  dns.setErrorReplyCode(DNSReplyCode::NoError);
  dns.start(53, "*", AP_IP);

  server.on("/", HTTP_GET, handleRoot);
  server.on("/scan", HTTP_GET, handleScan);
  server.on("/save", HTTP_POST, handleSave);
  server.on("/result", HTTP_GET, handleResult);
  server.onNotFound(handleOther);
  server.begin();
  Serial.printf("Portal: rede %s, senha %s, http://%s/\n", apSsid.c_str(), apPass.c_str(),
                AP_IP.toString().c_str());

  hooks.showInstructions(apSsid.c_str(), apPass.c_str());
  lastActivity = millis();

  for (;;) {
    dns.processNextRequest();
    server.handleClient();
    pollTest();
    if (state == OK && millis() - okAt > SUCCESS_LINGER_MS) {
      shutdown();
      return PORTAL_SAVED;
    }
    if (millis() - lastActivity > PORTAL_IDLE_MS) {
      Serial.println("Portal: 5 min sem uso, saindo");
      shutdown();
      return PORTAL_TIMEOUT;
    }
    if (!hooks.tick()) {
      Serial.println("Portal: cancelado pelo botão");
      shutdown();
      return PORTAL_CANCELLED;
    }
    delay(2);
  }
}
