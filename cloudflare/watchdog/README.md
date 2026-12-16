# Watchdog do Update forecast (Cloudflare Worker)

O `schedule` do GitHub Actions não tem garantia de horário: nos primeiros dias do repositório,
só 2 de ~21 execuções agendadas rodaram, com 45–65 min de atraso. Este Worker garante a
execução de cada hora.

## Como funciona

A cada 15 min (`3,18,33,48 * * * *`, UTC), o Worker:

1. Lê os `cron:` do próprio [`update_forecast.yml`](../../.github/workflows/update_forecast.yml)
   (no `raw.githubusercontent.com`; o repositório é público) e acha o último horário previsto.
   Se o cron do workflow mudar, o Worker acompanha sem mudar nada aqui.
2. Se o workflow tiver sido **desativado por inatividade** (60 dias sem commit), ele o reativa.
   Um workflow desativado à mão é respeitado e fica como está.
3. Procura execuções criadas a partir de 5 min antes do horário:
   - alguma terminou com sucesso, ou ainda está rodando → não faz nada;
   - nenhuma (o agendamento não veio) ou só falhas → dispara (`workflow_dispatch`), até
     3 execuções por horário.
4. Se o horário continuar sem publicação 45–60 min depois, manda **um** aviso pelo ntfy
   (opcional). Um erro do próprio Worker gera no máximo um aviso por hora.

O primeiro tique cai 3 min depois do horário (:15 → :18), e a publicação leva ~2 min, então
fica pronta antes da busca do aparelho às :25. O agendamento do GitHub continua ativo: quem
chegar primeiro publica e o outro vê isso. Se os dois dispararem juntos, o `concurrency` do
workflow põe um na fila, e a execução agendada que chega depois de o horário já ter sido
publicado para logo no começo (job `gate`, `scripts/schedule_gate.py`), sem coletar de novo.

Os disparos do Worker aparecem no Actions como `workflow_dispatch` feitos pelo bot do App.
Para medir quanto o agendamento do GitHub falha:

```bash
gh run list -w "Update forecast" --event schedule -L 100 --json createdAt
gh run list -w "Update forecast" --event workflow_dispatch -L 100 --json createdAt,actor -q '.[]|[.createdAt,.actor.login]|@tsv'
```

## Custo

Tudo no plano gratuito. Cloudflare: ~96 execuções por dia (o limite é 100 mil), 1 Cron
Trigger, ~2 ms de CPU cada (o limite é 10 ms). GitHub: ~5 chamadas de API por tique (o
limite é 5 000 por hora), e os minutos do Actions são grátis em repositório público.

## Instalação (uma vez)

### 1. Criar o GitHub App

1. GitHub → **Settings → Developer settings → GitHub Apps → New GitHub App**
   (<https://github.com/settings/apps/new>).
2. Preencha:
   - **GitHub App name**: um nome único, por exemplo `surf-fetch-watchdog-<seu usuário>`.
   - **Homepage URL**: a URL do repositório.
   - **Webhook**: desmarque **Active**.
   - **Repository permissions → Actions: Read and write**. Nenhuma outra permissão
     (Metadata: read-only vem automática).
   - **Where can this GitHub App be installed?**: **Only on this account**.
3. **Create GitHub App**. Anote o **App ID** que aparece no topo da página.
4. Na mesma página, **Private keys → Generate a private key**. Baixa um arquivo `.pem`.
   Guarde **fora do repositório** (o `.gitignore` recusa `*.pem`, mas não conte com isso).
5. No menu da esquerda, **Install App → Install** → **Only select repositories** →
   `surf_fetch`.

A chave não vence. Se vazar, o máximo que ela permite é disparar e reativar os workflows
deste repositório; ela não lê nem altera código. Para revogar, apague a chave na página do App.

### 2. Publicar o Worker

Precisa de uma conta Cloudflare (gratuita) e do Node 20+.

```bash
cd cloudflare/watchdog
npx wrangler@4 login                         # abre o navegador
npx wrangler@4 deploy                        # cria o Worker e o Cron Trigger
npx wrangler@4 secret put GH_APP_ID          # cole o App ID
npx wrangler@4 secret put GH_APP_PRIVATE_KEY < /caminho/da/chave.pem
```

O Worker não tem URL pública (`workers_dev = false`): ele só roda no cron.

### 3. Aviso no celular (opcional)

1. Instale o app **ntfy** e assine um tópico difícil de adivinhar (o tópico funciona como
   senha), por exemplo `surf-fetch-` seguido de letras aleatórias.
2. `npx wrangler@4 secret put NTFY_URL` → `https://ntfy.sh/<seu tópico>`.

Sem `NTFY_URL`, o Worker só registra no log.

### 4. Conferir

```bash
npx wrangler@4 tail          # mostra o veredito de cada tique, por exemplo {"action":"skip","reason":"publicado",...}
```

No painel da Cloudflare: **Workers & Pages → surf-fetch-watchdog → Logs**.

## Testes

```bash
cd cloudflare/watchdog && npm test     # ou, da raiz: .venv/bin/python -m pytest -q tests/test_watchdog.py
```

Testam o cron do workflow real, a decisão (disparar, esperar, repetir, alertar), o JWT do App
com chave PKCS#1 (o formato que o GitHub entrega) e o fluxo inteiro com um GitHub simulado.
