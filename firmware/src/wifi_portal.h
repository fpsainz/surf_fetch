// Configuração pelo celular: ponto de acesso próprio + portal cativo.
//
// A placa cria a rede "SurfFetch-XXXX" (WPA2, senha aleatória mostrada no e-paper), o
// celular abre a página sozinho (DNS cativo) e escolhe os 2 picos, o intervalo da troca
// das telas (panel_config.h) e a rede da casa. A placa testa a conexão antes de salvar;
// só uma rede que conectou de fato vai para a NVS. Com uma rede já salva, dá para mudar
// só os picos e o intervalo, sem digitar a senha de novo.
#pragma once

#include <Arduino.h>

struct WifiCreds {
  String ssid;
  String pass;
};

// Credenciais salvas pelo portal (NVS, namespace "wifi"). false se não há nenhuma.
bool loadWifiCreds(WifiCreds &out);
// false se a NVS não gravou (cheia ou com defeito): o portal mostra a falha.
bool saveWifiCreds(const WifiCreds &creds);

struct PortalHooks {
  // Desenha as instruções no e-paper (nome e senha da rede da placa).
  void (*showInstructions)(const char *apSsid, const char *apPass);
  // Chamado a cada volta do laço: renova prazos/watchdog. Devolve false para cancelar.
  bool (*tick)();
  // Diagnóstico da placa para o rodapé da página (texto simples, uma informação por
  // linha; o portal escapa o HTML). nullptr = sem diagnóstico.
  String (*diagnostics)();
};

enum PortalResult { PORTAL_SAVED, PORTAL_TIMEOUT, PORTAL_CANCELLED };

// Roda o portal até salvar (rede testada, ou só picos/intervalo com a rede mantida),
// cancelar ou passar 5 min sem uso.
// Ao voltar, o rádio está desligado (WIFI_OFF).
PortalResult runWifiPortal(const PortalHooks &hooks, const String &currentSsid);
