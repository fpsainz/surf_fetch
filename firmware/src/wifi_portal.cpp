#include "wifi_portal.h"

#include <DNSServer.h>
#include <Preferences.h>
#include <WebServer.h>
#include <WiFi.h>
#include <esp_random.h>

#include <algorithm>
#include <vector>

#include "battery_model.h"
#include "panel_config.h"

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
bool wifiKept = false;  // salvou só picos/intervalo, com a rede que já estava salva
PanelConfig panel;      // o que a página mostra (lido da NVS ao abrir o portal)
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
h2{font-size:17px;margin:0 0 2px}
.sw{display:flex;gap:10px;align-items:center;font-weight:400;margin-top:12px}
.sw input{appearance:none;-webkit-appearance:none;flex:none;width:44px;height:26px;margin:0;
 border-radius:13px;background:#bbb;position:relative;transition:background .15s}
.sw input::after{content:'';position:absolute;top:3px;left:3px;width:20px;height:20px;
 border-radius:50%;background:#fff;transition:left .15s}
.sw input:checked{background:#111}
.sw input:checked::after{left:21px}
.sw input:disabled{opacity:.35}
.est{background:#f4f4f1;border-radius:8px;padding:10px 12px;margin-top:14px;font-size:14px}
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
details{text-align:left;margin:0 0 10px}
summary{cursor:pointer;text-align:center}
details p{margin:6px 0 0;line-height:1.5}
)CSS";

String head(const char *title, int refreshS = 0) {
  String h = F("<!DOCTYPE html><html lang=pt-BR><head><meta charset=utf-8>"
               "<meta name=viewport content='width=device-width,initial-scale=1'>");
  if (refreshS > 0) h += "<meta http-equiv=refresh content='" + String(refreshS) + ";url=/result'>";
  h += "<title>";
  h += title;
  h += "</title><style>";
  h += FPSTR(CSS);
  h += F("</style></head><body><main><header><h1>Surf Fetch · Configuração</h1>"
         "<p>Picos, troca das telas e rede Wi-Fi do painel</p></header>");
  return h;
}

static String (*diagFn)() = nullptr;

String tail() {
  String h = F("<footer>");
  if (diagFn) {
    String d = diagFn(), lines;
    int from = 0;
    while (from < (int)d.length()) {
      int nl = d.indexOf('\n', from);
      if (nl < 0) nl = d.length();
      if (lines.length()) lines += F("<br>");
      lines += esc(d.substring(from, nl));
      from = nl + 1;
    }
    h += "<details><summary>Diagnóstico da placa</summary><p>" + lines + "</p></details>";
  }
  return h + F("A rede da placa desliga sozinha após 5 min sem uso.</footer></main></body></html>");
}

// Lista dos 30 picos, agrupada por região, com `selected` no atual.
String spotSelect(const char *name, const String &selected) {
  String h = "<select id=" + String(name) + " name=" + String(name) + ">";
  const char *group = nullptr;
  for (int i = 0; i < N_ALL_SPOTS; i++) {
    const SpotInfo &s = ALL_SPOTS[i];
    if (!group || strcmp(group, s.region) != 0) {
      if (group) h += F("</optgroup>");
      group = s.region;
      h += "<optgroup label=\"" + esc(s.region) + "\">";
    }
    h += "<option value=\"" + esc(s.key) + "\"" + (selected == s.key ? " selected" : "") + ">" +
         esc(s.name) + "</option>";
  }
  if (group) h += F("</optgroup>");
  return h + "</select>";
}

// Estimativa de bateria de cada combinação (battery_model.h), em mAh por dia:
// E[relógio][noite 5 min][intervalo]. O celular recalcula os textos a cada escolha.
String estimateScript() {
  String t = "[";
  for (int c = 0; c < 3; c++) {
    t += c ? ",[" : "[";
    for (int n = 0; n < 2; n++) {
      t += n ? ",[" : "[";
      bool first = true;
      for (int m : rotation::OPTIONS_MIN) {
        if (!first) t += ",";
        first = false;
        t += String(battery::perDay((ClockMode)c, n, m).total(), 1);
      }
      t += "]";
    }
    t += "]";
  }
  t += "]";
  String h = "<script>var E=" + t + ",CAP=" + String(battery::CAPACITY_MAH * battery::USABLE, 0) +
             ",BAT=" + String(battery::CAPACITY_MAH, 0) + ";";
  h += F("function g(i){return document.getElementById(i)}"
         "function f(t){var d=CAP/t;return d<60?'~'+Math.round(d)+' dias':"
         "'~'+(d/30.4).toFixed(1).replace('.',',')+' meses'}"
         "var CL=['A cada minuto','A cada 5 min','Sem relógio'],EL=[];"
         "function u(){var c=+g('clock').value,s=g('n5'),i=g('every').selectedIndex;"
         "s.disabled=c!=0;var n=(s.checked&&c==0)?1:0;"
         "for(var k=0;k<3;k++)g('clock').options[k].text=CL[k]+' · '+f(E[k][k==0?n:0][i]);"
         "var ev=g('every').options;for(var k=0;k<ev.length;k++){if(!EL[k])EL[k]=ev[k].text;"
         "ev[k].text=EL[k]+' · '+f(E[c][n][k])}"
         "g('n5t').textContent='De 5 em 5 min à noite (22h às 5h30) · '+f(E[0][1][i]);"
         "var t=E[c][n][i];g('est').innerHTML='<b>Bateria: '+f(t)+'</b> com esta escolha (~'+"
         "Math.round(t)+' mAh por dia, bateria de '+BAT+' mAh). Estimativa: o tempo acordado foi "
         "medido na placa, a corrente não.'}"
         "['clock','every','n5'].forEach(function(i){g(i).addEventListener('change',u)});u();"
         "</script>");
  return h;
}

String panelCard() {
  String h = F("<div class=card><h2>Painel</h2>"
               "<p class=hint>A placa mantém os 2 picos sempre baixados. O clique troca entre eles.</p>"
               "<label for=spot0>Pico 1</label>");
  h += spotSelect("spot0", panel.spot[0]);
  h += F("<label for=spot1>Pico 2</label>");
  h += spotSelect("spot1", panel.spot[1]);
  // O mesmo pico não pode ser escolhido nas duas listas: cada uma desativa o pico escolhido
  // na outra. Uma opção já selecionada nunca é desativada (o navegador não a enviaria). O
  // /save recusa os dois iguais de qualquer forma.
  h += F("<script>(function(){var a=document.getElementById('spot0'),"
         "b=document.getElementById('spot1');"
         "function d(x,y){for(var i=0;i<x.options.length;i++){var o=x.options[i];"
         "o.disabled=o.value==y.value&&o.value!=x.value}}"
         "function s(){d(a,b);d(b,a)}"
         "a.addEventListener('change',s);b.addEventListener('change',s);s()})()</script>");
  h += F("<label for=every>Troca das telas (5h30 às 22h)</label><select id=every name=every>");
  for (int m : rotation::OPTIONS_MIN) {
    h += "<option value=" + String(m) + (m == panel.everyMin ? " selected" : "") + ">";
    h += m == 60 ? String("A cada 1 hora") : "A cada " + String(m) + " min";
    h += "</option>";
  }
  h += F("</select><p class=hint>À noite fica a tela Surf hoje.</p>"
         "<label for=clock>Relógio no canto</label><select id=clock name=clock>");
  static const char *CLOCK_LABELS[] = {"A cada minuto", "A cada 5 min", "Sem relógio"};
  for (int c = 0; c < 3; c++)
    h += "<option value=" + String(c) + (c == panel.clock ? " selected" : "") + ">" +
         CLOCK_LABELS[c] + "</option>";
  h += F("</select><p class=hint>Sem relógio, o canto mostra a data, o Wi-Fi com a hora da "
         "última atualização e a bateria.</p><label class=sw><input type=checkbox id=n5 "
         "name=night5 value=1");
  if (panel.nightEvery5) h += F(" checked");
  h += F("><span id=n5t>De 5 em 5 min à noite (22h às 5h30)</span></label>"
         "<p id=est class='est'></p></div>");
  h += estimateScript();
  return h;
}

String form(const String &prefill) {
  String h = F("<form method=post action=/save>");
  h += panelCard();
  h += F("<div class=card><h2>Wi-Fi</h2><label for=sel>Rede</label><select id=sel name=sel>");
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
         "<p class=hint>Deixe em branco se a rede for aberta. A placa testa a conexão antes de salvar.");
  if (currentSsid.length())
    h += F(" Para manter a rede salva, deixe-a escolhida e a senha em branco.");
  h += F("</p><button>Salvar</button></div></form>");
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
  Serial.println("Portal: testando a rede escolhida");  // sem o nome: o log sai da placa
}

void pollTest() {
  if (state != TESTING) return;
  lastActivity = millis();
  wl_status_t st = WiFi.status();
  uint32_t elapsed = millis() - testStart;
  if (st == WL_CONNECTED) {
    if (!saveWifiCreds({testSsid, testPass})) {
      fail("A rede conectou, mas a placa não conseguiu salvar. Tente de novo.");
      return;
    }
    state = OK;
    okAt = millis();
    okIp = WiFi.localIP().toString();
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
  send(head("Configuração do painel") + currentBox() + form(currentSsid) + tail());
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
  PanelConfig want;
  want.spot[0] = server.arg("spot0");
  want.spot[1] = server.arg("spot1");
  want.everyMin = server.arg("every").toInt();
  want.clock = (ClockMode)server.arg("clock").toInt();
  want.nightEvery5 = want.clock == CLOCK_EVERY_MINUTE && server.hasArg("night5");
  String err;
  if (spotIndex(want.spot[0]) < 0 || spotIndex(want.spot[1]) < 0) err = "Escolha os dois picos.";
  else if (want.spot[0] == want.spot[1]) err = "Escolha dois picos diferentes.";
  else if (!rotation::validEvery(want.everyMin)) err = "Escolha o intervalo da troca das telas.";
  else if (!clockmode::valid(server.arg("clock").toInt())) err = "Escolha como fica o relógio.";
  else if (!ssid.length() && !currentSsid.length()) err = "Escolha uma rede na lista ou digite o nome.";
  else if (ssid.length() > 32) err = "O nome da rede tem no máximo 32 caracteres.";
  else if (pass.length() && (pass.length() < 8 || pass.length() > 63))
    err = "A senha de uma rede WPA tem de 8 a 63 caracteres.";
  if (!err.length() && !savePanelConfig(want)) err = "A placa não conseguiu salvar. Tente de novo.";
  if (err.length()) {
    send(head("Configuração do painel") + "<div class='msg err'>" + esc(err) + "</div>" + form(ssid) + tail());
    return;
  }
  panel = want;
  Serial.printf("Portal: picos %s e %s, troca a cada %d min, relogio %d%s\n",
                want.spot[0].c_str(), want.spot[1].c_str(), want.everyMin, (int)want.clock,
                want.nightEvery5 ? " (noite 5 min)" : "");
  // A rede salva continua escolhida e a senha veio em branco: mantém a rede, sem testar.
  if (!ssid.length() || (ssid == currentSsid && !pass.length())) {
    testSsid = currentSsid;
    wifiKept = true;
    state = OK;
    okAt = millis();
    return redirect("/result");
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
      if (wifiKept) {
        send(head("Configuração salva") + "<div class='msg ok'><p class=big>✓ Salvo</p>"
             "Picos, troca das telas e relógio salvos. A rede <b>" + esc(testSsid) + "</b> continua a mesma.</div>"
             "<p>Em alguns segundos a placa reinicia, a rede <b>" + esc(apSsid) +
             "</b> some e a previsão aparece na tela. Pode fechar esta página.</p>" + tail());
        return;
      }
      send(head("Wi-Fi configurado") + "<div class='msg ok'><p class=big>✓ Conectado</p>"
           "O painel entrou na rede <b>" + esc(testSsid) + "</b> (IP " + esc(okIp) + ") e salvou a "
           "configuração.</div><p>Em alguns segundos a placa reinicia, a rede <b>" + esc(apSsid) +
           "</b> some e a previsão aparece na tela. Pode fechar esta página.</p>" + tail());
      return;
    case FAILED:
      send(head("Configuração do painel") + "<div class='msg err'><p class=big>Não deu certo</p>" +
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

bool saveWifiCreds(const WifiCreds &creds) {
  Preferences p;
  if (!p.begin("wifi", false)) return false;
  // putString devolve os bytes gravados; 0 = falhou. Senha vazia (rede aberta) grava 0
  // bytes de propósito, então ela é conferida lendo de volta.
  bool ok = p.putString("ssid", creds.ssid) == creds.ssid.length();
  p.putString("pass", creds.pass);
  ok = ok && p.getString("pass", "\x01") == creds.pass && p.getString("ssid", "") == creds.ssid;
  p.end();
  return ok;
}

// ------------------------------------------------------------------ portal

PortalResult runWifiPortal(const PortalHooks &hooks, const String &current) {
  currentSsid = current;
  state = IDLE;
  wifiKept = false;
  panel = loadPanelConfig();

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

  diagFn = hooks.diagnostics;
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
