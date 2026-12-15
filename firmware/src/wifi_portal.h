// Configuração do Wi-Fi pelo celular: ponto de acesso próprio + portal cativo.
//
// A placa cria a rede "SurfFetch-XXXX" (WPA2, senha aleatória mostrada no e-paper), o
// celular abre a página sozinho (DNS cativo) e escolhe a rede da casa. A placa testa a
// conexão antes de salvar; só uma rede que conectou de fato vai para a NVS.
#pragma once

#include <Arduino.h>

struct WifiCreds {
  String ssid;
  String pass;
};

// Credenciais salvas pelo portal (NVS, namespace "wifi"). false se não há nenhuma.
bool loadWifiCreds(WifiCreds &out);
void saveWifiCreds(const WifiCreds &creds);

struct PortalHooks {
  // Desenha as instruções no e-paper (nome e senha da rede da placa).
  void (*showInstructions)(const char *apSsid, const char *apPass);
  // Chamado a cada volta do laço: renova prazos/watchdog. Devolve false para cancelar.
  bool (*tick)();
};

enum PortalResult { PORTAL_SAVED, PORTAL_TIMEOUT, PORTAL_CANCELLED };

// Roda o portal até salvar uma rede testada, cancelar ou passar 5 min sem uso.
// Ao voltar, o rádio está desligado (WIFI_OFF).
PortalResult runWifiPortal(const PortalHooks &hooks, const String &currentSsid);
