// Preferências do painel escolhidas no celular (mesma página do Wi-Fi): os 2 picos que a
// placa mantém baixados, o intervalo da troca automática das telas e o relógio do canto
// (a cada minuto, a cada 5 min ou sem relógio; opção de 5 em 5 min à noite).
// NVS, namespace "panel".
#pragma once

#include <Arduino.h>

#include "clock_mode.h"
#include "rotation.h"
#include "spots_list.h"

struct PanelConfig {
  String spot[2] = {"quebra-mar", "morro-do-maluf"};  // padrão até a primeira escolha
  int everyMin = rotation::DEFAULT_EVERY_MIN;
  ClockMode clock = CLOCK_EVERY_MINUTE;
  bool nightEvery5 = true;   // com o relógio a cada minuto: de 5 em 5 min das 22h às 5h30 (padrão desde 16/12)
};

// Índice do pico em ALL_SPOTS, ou -1 se a chave não existe (pico removido do spots.json).
int spotIndex(const String &key);

// Lê a configuração; o que faltar ou não for válido fica com o padrão.
PanelConfig loadPanelConfig();
// false se a NVS não gravou. Só grava valores válidos (picos da lista, diferentes entre si,
// intervalo e relógio entre as opções).
bool savePanelConfig(const PanelConfig &cfg);
