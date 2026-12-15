# Firmware: CrowPanel ESP32-S3 5.79" (792x272)

Mostra no e-paper as telas que a GitHub Action publica no Pages:
`https://fpsainz.github.io/surf_fetch/<pico>/<tela>`, framebuffers 1bpp de 26 928 bytes.

## 1. Wi-Fi: configurado pelo celular

A rede da casa **não fica no código nem no repositório**: ela é escolhida numa página
servida pela própria placa e salva só na memória dela (NVS).

1. Ligue a placa sem rede salva (primeira vez) ou, para trocar de rede, **segure EXIT e
   aperte RESET**, mantendo o EXIT por 1 s.
2. O e-paper mostra um **QR code**, o nome da rede da placa (`SurfFetch-XXXX`) e uma
   senha aleatória, nova a cada vez.
3. Leia o QR com a câmera do celular (ou entre na rede à mão). A página de configuração
   abre sozinha. Se não abrir, acesse `http://192.168.4.1`.
4. Escolha a rede da casa na lista (ou digite o nome, se for oculta), digite a senha e
   toque em **Salvar e testar**.
5. A placa testa a conexão. **Só salva se conectar.** Se der certo, ela reinicia e mostra a
   previsão. Se falhar, a página explica o motivo (rede não encontrada, senha recusada,
   tempo esgotado) e deixa tentar de novo.

- O painel só enxerga redes de **2,4 GHz**.
- Qualquer botão cancela a configuração. Sem uso por 5 min, a rede da placa desliga e o
  painel volta a dormir.
- Sem rede salva, um timer não abre o portal sozinho (gastaria bateria a cada hora): a
  tela avisa "Wi-Fi nao configurado", e qualquer botão abre a configuração.

### Opcional: `secrets.h`

Para desenvolvimento, dá para gravar uma rede padrão junto com o firmware. Ela só vale
enquanto nada foi salvo pelo portal. O arquivo está no `.gitignore`:

```bash
cd firmware
cp src/secrets.h.example src/secrets.h   # edite WIFI_SSID e WIFI_PASSWORD
```

O build funciona com ou sem esse arquivo.

## 2. Build e upload (PlatformIO)

Pela linha de comando, dentro de `firmware/`:

```bash
pio run                      # compila
pio run -t upload            # grava (cabo USB-C na porta do ESP32-S3)
pio device monitor           # log serial, 115200
```

No VS Code, abra a pasta `firmware/` (ou use o menu do PlatformIO) e use
**Build**, **Upload** e **Monitor** na barra de status.

Se o upload não achar a porta, segure **BOOT**, toque em **RESET** e solte o BOOT
para entrar no modo de gravação. Depois do upload, aperte **RESET**.

No WSL, a porta USB precisa ser repassada com o `usbipd` (`usbipd attach --wsl --busid …`)
ou o upload pode ser feito pelo PlatformIO do Windows.

## Uso

| Botão | Ação |
|---|---|
| Rotativo para cima | tela anterior |
| Rotativo para baixo | próxima tela (`forecast` → `forecast_14d` → `weather`) |
| Clique curto no rotativo / EXIT | troca o pico (`quebra-mar` ↔ `morro-do-maluf`) |
| **Clique longo (segure ~2 s)** no rotativo / EXIT | **força a atualização** da tela atual |
| **Segurar EXIT e apertar RESET** | abre a configuração do Wi-Fi |

O pico e a tela escolhidos ficam salvos na NVS e sobrevivem a reset e falta de energia.
Depois de um clique, o painel fica acordado por 15 s esperando novos cliques e volta a
dormir.

**Clique longo:** funciona com o painel dormindo ou acordado. Segure o clique do rotativo
ou o EXIT até a tela começar a atualizar (2 s; não precisa soltar antes). O firmware
ignora o cache local e o ETag, liga o Wi-Fi e baixa a versão mais recente da tela atual.
Ele também fura o cache de ~10 min do CDN do Pages. O arquivo só é aceito com exatamente
26 928 bytes, e a tela é sempre redesenhada, para confirmar o clique. Se o download
falhar, aparece "Falha ao atualizar" por 3 s e volta a última cópia boa.

## Relógio em tempo real, status de sync e estratégia híbrida de refresh

Na tela principal (`forecast.bin`), o Python deixa em branco a área direita do topo (`x=576..792, y=0..48`) para o ESP32 desenhar, em preto sobre branco, a hora grande (`HH:MM`) e, à direita dela, a data (`ter 15/12`) e o indicador da última sincronização. As fontes são as mesmas das telas, Barlow Condensed na hora e Inter no resto, convertidas para Adafruit-GFX em `src/fonts_ui.h` por `tools/make_gfx_fonts.py` (mesma rasterização 4x + limiar do renderer):

- **Sincronização NTP (`America/Sao_Paulo`, `UTC-3`):** sempre que conecta ao Wi-Fi, o RTC interno é acertado via NTP (`a.st1.ntp.br` / `pool.ntp.org`).
- **Indicador honesto de sincronização (sem enganar o estado do rádio em Deep Sleep):** como o Wi-Fi fica desligado entre os ciclos de rede, o painel persiste na NVS (`sync_st` / `sync_ts`) o resultado da última tentativa real de sync (NTP + busca condicional do `forecast.bin`):
  - **Sucesso:** ícone de Wi-Fi nítido + `HH:MM` com o horário do último sync.
  - **Falha / Offline:** ícone de Wi-Fi cortado + `Falha HH:MM` (ou `Offline` se nunca sincronizou / sem hora válida), sinalizando que os dados podem estar defasados.
  - **Baixando:** antes de ligar o Wi-Fi, o canto mostra `Baixando...` por refresh parcial, e volta ao resultado quando o GET termina. Num clique que troca de tela, a cópia em cache aparece na hora com `Baixando`, sem esperar o Wi-Fi.
- **Relógio nas 3 telas:** `forecast_14d.bin` e `weather.bin` têm a mesma área do relógio da tela principal, com o mesmo refresh parcial a cada minuto (a tela Tempo tinha só o canto de Wi-Fi e bateria até dez/2026).
- **Bateria (opcional, exige soldar):** a placa não liga o conector BAT a nenhum GPIO (o pino CHRG do TP4054 também fica solto). Para medir, solde um divisor de **2 × 100 kΩ**: ponto `BAT` → 100 kΩ → **IO9** (conector GPIO) → 100 kΩ → `GND`. Gasta ~18 µA. O firmware lê o IO9 antes de ligar o Wi-Fi e mostra um ícone de 4 barras (curva de LiPo: 3,3 V = 0 %, 4,2 V = 100 %). Sem o divisor, o pino cai a 0 V com o pull-down interno e o ícone não aparece. Bateria usada no projeto: LiPo 505573, 3,7 V, 3000 mAh.
- **Partial refresh a cada 1 minuto:** o ESP32 dorme em **Deep Sleep** alinhado à virada exata do minuto (`60 - tm_sec` s), acorda usando só o RTC interno (sem ligar Wi-Fi nem baixar o `forecast.bin`) e atualiza apenas a área do relógio/status (`x=576..792, y=0..48`) via refresh diferencial parcial (~450 ms), sem piscar o restante da tela.
- **Full refresh completo (`792x272`):** executado automaticamente sempre que uma nova previsão é baixada (nos horários `HH:25` em `UPDATE_HOURS` com GET condicional `If-None-Match`; veja a publicação atrasada abaixo), ao trocar de pico/tela pelo botão ou portal, no clique longo, ou periodicamente a cada **60 minutos** para eliminar qualquer ghosting acumulado.
- **Cache na flash (LittleFS) + economia de rádio:** cada uma das 6 telas fica salva com seu ETag e o `Last-Modified`; em caso de falha da sincronização (Wi-Fi, TLS ou HTTP), há backoff de 15 min enquanto o relógio segue rodando pelo RTC interno.
- **Publicação atrasada:** a Action começa às `HH:15`, mas o cron do GitHub pode atrasar e o CDN do Pages guarda o arquivo por ~10 min. Se às `HH:25` a cópia ainda tem `Last-Modified` anterior às `HH:15` (é a da hora anterior), o firmware confere de novo às `HH:40` e às `HH:55` (GET condicional; o relógio já acorda todo minuto, e as outras telas acordam nesses horários). Se nem às `HH:55` chegar, espera o próximo `HH:25`. Sem `Last-Modified` na resposta, vale o comportamento antigo (uma conferência por horário). A lógica fica em `src/freshness.h` e é testada no PC: `pytest tests/test_firmware_freshness.py`.
- O canal e o BSSID do roteador ficam na memória RTC (reconexão rápida), e o painel é desligado (`GPIO 7` em `LOW`) durante todo o Deep Sleep.

## Rede de segurança

- **Limite rígido de 45 s acordado sem interação.** Uma tarefa independente, em outro
  núcleo, põe o chip em deep sleep quando o prazo vence, mesmo no meio de um GET, de um
  handshake TLS ou de uma espera pelo BUSY do painel. O GPIO 7 vai para LOW e fica travado
  assim durante o sono. Cada clique renova o prazo.
- **Watchdog de tarefas (60 s).** Se nem essa tarefa rodar, o chip reinicia. Depois de um
  reset por watchdog, pânico ou queda de tensão (brownout), o firmware não tenta nada:
  volta direto a dormir até o próximo horário, para um defeito não virar um laço que
  drena a bateria.
- Os tempos de Wi-Fi (5 s + 12 s), NTP (5 s) e HTTP (10 s) cabem nesse orçamento no caso
  normal.
- Um botão preso em LOW deixa de gerar cliques e fica fora do despertar até ser solto.

Se o Wi-Fi ou o download falhar, a tela continua com a última imagem. Cada tela traz a
hora da coleta no cabeçalho, então dá para ver se o dado está velho.

## Versões fixas

O `platformio.ini` fixa a plataforma (`espressif32@9.0.0`, core Arduino 4.0 / ESP-IDF 6.1),
o pacote do framework e as bibliotecas (GxEPD2 1.6.9, Adafruit GFX 2.0.1, Adafruit
BusIO 1.17.4), então o build é o mesmo hoje e daqui a um ano. Para atualizar, mude as
versões ali e teste na placa.

## Pinos

| Função | GPIO |
|---|---|
| Alimentação do painel | 7 |
| SPI MOSI / CLK / CS | 11 / 12 / 45 |
| DC / RST / BUSY | 46 / 47 / 48 |
| Rotativo cima / baixo / clique | 1 / 2 / 3 |
| EXIT | 6 |

Driver: `GxEPD2_579_GDEY0579T93` (SSD1683, 792x272). O `.bin` usa bit 1 = preto e é
desenhado com `drawBitmap(..., GxEPD_BLACK)`.
