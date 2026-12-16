# Briefing das 3 telas

As versões aprovadas estão em `docs/telas/` e as decisões em `docs/decisoes.md` (leia antes).

Cada tela responde **uma** pergunta. Primária = herói (lido a 1–2 m). Secundária = o que
explica o herói (3–4 itens). Terciária = só se sobrar espaço, em tamanho pequeno, ou sai.
Campos entre crases são do `forecast.json` (ver `tests/test_render_html.py::fc14`).

## Comum às 3 telas

- Nome do pico e indicador de página (1/3, 2/3, 3/3) — discreto.
- **Desenhado pelo firmware** (o Python deixa a área livre — ver design-system):
  relógio (nas 3 telas, atualizado a cada minuto), estado da sincronização (hora do último
  sync, "Baixando", "Falha", "Offline"), Wi-Fi e bateria (LiPo 3000 mAh; só aparece com o
  divisor no IO9).
- Sincroniza às HH:25 (rechecagem :40/:55). A navegação é pela roda; EXIT volta.

## 1. Surf hoje — `forecast.bin`

**Pergunta:** "Vale a pena surfar hoje? Agora ou quando?"

- **Primária**
  - Veredito de agora em palavras + nível — `blocks[0].score`, `rating` (escala do motor:
    FLAT < 2 · RUIM < 4 · REGULAR < 6 · BOM < 8 · CLÁSSICO).
  - Altura na arrebentação agora (faixa) — `blocks[0].h_min/h_max`.
  - Melhor janela de hoje (horário + veredito) — `best_window_today` (`window`, `score`,
    `rating`, `why`). **Só aparece quando vale a pena: `score >= 4` (REGULAR ou melhor).**
    Decisão do usuário (15/12/2026): em dia muito ruim, com onda pequena, "melhor janela RUIM"
    é ruído. Como o motor limita a nota a 2,5 quando a onda fica abaixo do `min_surfable_m` do
    pico, `score >= 4` já exclui a onda pequena.
    - No lugar dela (aprovado): "Próximo bom Sáb 26 · 0,6 m", o primeiro dia de
      `daily_forecast` com `best_score >= 4`, ou "Sem dia bom em 14 dias".
- **Secundária**
  - Swell: período e direção (cardeal) — `blocks[0].period`, `swell_card`, `swell_dir`.
  - Vento: nós, tipo (terral/lateral/maral) e rajada — `wind_kt`, `wind_type`, `gust_kt`,
    `wind_dir`.
  - Maré: subindo/descendo e próxima cheia/seca com hora e altura — `tide_trend`, `tides`,
    curva horária `tide_24h` (25 valores a partir das 06h).
  - **Temperatura da água** — `water_c` (°C inteiro; temperatura da superfície do mar do
    Open-Meteo, modelo ECMWF, na hora mais próxima; `null` se faltar — esconda o item).
  - Evolução em 16 h a partir do bloco atual (anda com o relógio): altura hora a hora `day.h` (16, topo da faixa) e `day.lo` (base), vento hora a hora `day.w`
    (kt), `day.wd` (graus, de onde vem) e `day.wt` (T/L/M = Terral/Lateral/Maral), nota por 3 h `day.s` (6),
    3 períodos manhã/tarde/fim de tarde `day.periods` (`lo`,`hi`,`s`,`p`,`c`,`w`,`wt`).
  - Alerta de swell (só swells com pico nos dias 8–14): etiqueta `⚠ SWELL QUA 23` ao lado de AGORA — `swell_alert`.
- **Terciária**
  - Energia (kJ) e rótulo — `energy_kj`, `power_label`.
  - Confiança da previsão — `confidence` (ALTA/MÉDIA/BAIXA).
  - Nascer/pôr do sol (janela com luz) — `weather_now.sunrise/sunset`.
  - Amanhã: melhor janela — `best_window_tomorrow` (mesma regra `score >= 4`).
  - Próximas 24–48 h: `next24` (h, score, temp, rain por 3 h), `next48` (h2 por 6 h, w por 3 h).
- **Falta no JSON (se o desenho precisar, acrescentar no pipeline):** período do swell hora a
  hora no dia (hoje só nos 4 `blocks` e nos 3 `day.periods`).

## 2. Surf 14 dias — `forecast_14d.bin`

**Pergunta:** "Quais dias das próximas duas semanas valem a pena?"

- **Primária**
  - Os dias bons destacados (nota do melhor horário do dia) — `daily_forecast[i].best_score`.
  - Altura máxima por dia — `surf_max`.
- **Secundária**
  - Período e direção do swell por dia — `period`, `swell_card`.
  - Fim de semana marcado (o usuário surfa mais nele).
  - Alertas de swell da semana de tendência (dias 8–14, todos), ao lado de TENDÊNCIA — `swell_alerts`.
  - Vento do dia: `w` (kt, máx. das médias horárias com luz) e `wt` (T/L/M) — existe, mas a linha de vento foi recusada (poluía).
  - Incerteza crescente com o prazo (dias 8–14 são tendência, não previsão).
- **Terciária**
  - Tempo do dia: ícone/condição, máx/mín, chuva % — `condition`, `temp_max`, `temp_min`,
    `precip_prob`, `storm`.
- **Falta:** melhor janela por dia.
- Escala de altura: `max(maior × 1,2; 0,8 m)` — mar fraco não pode parecer grande.

## 3. Tempo — `weather.bin`

**Pergunta:** "Como está o tempo agora e como fica hoje e na semana?"

- **Primária**
  - Temperatura agora + condição (ícone grande) — `weather_now.temp_c`, `condition`, `desc`.
- **Secundária**
  - Sensação (só se difere ≥ 2°), água, umidade, pressão + tendência — `feels_c`, `water_c`,
    `humidity_pct`, `pressure_hpa`, `pressure_trend`.
  - Vento agora na bússola da praia (terral/lateral/maral pelo `facing`), rajada só quando
    relevante — `blocks[0].wind_kt/gust_kt/wind_dir`, `facing`.
  - Próximas 24 h rolando: sol/lua, temperatura, vento (`next24.wind`/`wd`), faixa de chuva.
  - Pico de chuva e UV máximo de hoje com a hora — `next24.rain`, `uv_max`, `uv_peak`.
- **Terciária**
  - Próximos 7 dias em colunas: ícone, máx/mín, chuva %, fase da lua nas mudanças.
- Layout aprovado em 2026-12-15 (ver `docs/decisoes.md` e `docs/telas/tempo.png`).
