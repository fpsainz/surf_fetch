// Troca automática das telas do pico (decidida em 15/12/2026), sem dependência do Arduino
// para ser testada no PC (firmware/test/test_rotation.cpp).
//
// De dia (5h30 às 21h59) a tela muda sozinha a cada `every` minutos (10, 15, 20, 30 ou 60,
// escolhido no celular; padrão 30), contados a partir das 5h30: Surf hoje → Surf 14 dias →
// Tempo. A tela de cada troca sai do relógio ((minutos desde 5h30 / intervalo) % n), então
// 5h30 começa sempre em Surf hoje. À noite (22h às 5h29) fica a Surf hoje: às 22h ela
// volta para a tela, e cada troca da noite a mantém. O gráfico dela anda com a hora, então
// de madrugada ele já mostra a manhã do dia seguinte.
// Os botões não pausam a rotação: na próxima troca ela segue o relógio.
#pragma once
#include <stdint.h>

namespace rotation {

constexpr int DAY_START_MIN = 5 * 60 + 30;  // 5h30
constexpr int NIGHT_START_MIN = 22 * 60;    // 22h00
constexpr int DEFAULT_EVERY_MIN = 30;
constexpr int OPTIONS_MIN[] = {10, 15, 20, 30, 60};  // o que a página do celular oferece

inline bool validEvery(int every) {
  for (int o : OPTIONS_MIN)
    if (o == every) return true;
  return false;
}

// Tela da vez no minuto local (hour, min), ou -1 se este minuto não é uma troca.
// Um intervalo fora das opções vale como o padrão.
inline int screenAt(int hour, int min, int every, int nScreens) {
  if (nScreens <= 0 || hour < 0 || hour > 23 || min < 0 || min > 59) return -1;
  if (!validEvery(every)) every = DEFAULT_EVERY_MIN;
  const int t = hour * 60 + min;
  if (t == NIGHT_START_MIN) return 0;  // começo da noite: Surf hoje
  int off = t - DAY_START_MIN;
  if (off < 0) off += 24 * 60;
  if (off % every != 0) return -1;
  if (t >= NIGHT_START_MIN || t < DAY_START_MIN) return 0;  // noite: fica na Surf hoje
  return (off / every) % nScreens;
}

// Chave da troca em vigor no minuto (hour, min): o número da troca desde as 5h30
// (minutos desde 5h30 / intervalo), com NIGHT_KEY somado das 22h às 5h29, para que 22h00 seja
// sempre uma troca. Junto com o dia, o firmware guarda a última chave aplicada e troca
// sempre que ela muda: um despertar atrasado ou um clique na virada não perdem a troca.
constexpr int NIGHT_KEY = 10000;

inline int turnKey(int hour, int min, int every) {
  if (!validEvery(every)) every = DEFAULT_EVERY_MIN;
  const int t = hour * 60 + min;
  int off = t - DAY_START_MIN;
  if (off < 0) off += 24 * 60;
  const bool night = t >= NIGHT_START_MIN || t < DAY_START_MIN;
  return off / every + (night ? NIGHT_KEY : 0);
}

// Tela da troca em vigor (a da chave): de dia gira, à noite fica a Surf hoje.
inline int screenOfKey(int key, int nScreens) {
  if (nScreens <= 0) return 0;
  return key >= NIGHT_KEY ? 0 : key % nScreens;
}

// Este minuto muda o que a rotação mostra? As trocas do dia, mais 22h00 (vai para a Surf
// hoje) e 5h30 (recomeça). As trocas da noite só mantêm a Surf hoje: no modo sem relógio
// a placa não precisa acordar para elas.
inline bool isMeaningfulTurn(int hour, int min, int every) {
  const int t = hour * 60 + min;
  if (t == NIGHT_START_MIN || t == DAY_START_MIN) return true;
  if (t > NIGHT_START_MIN || t < DAY_START_MIN) return false;
  return screenAt(hour, min, every, 3) >= 0;
}

}  // namespace rotation
