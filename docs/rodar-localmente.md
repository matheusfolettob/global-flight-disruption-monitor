# Como rodar localmente

```mermaid
flowchart LR
    A[scripts/start.sh] --> B{Docker Desktop aberto?}
    B -- Não --> B1[Avisa e para]
    B -- Sim --> C{.env existe?}
    C -- Não --> C1[Cria a partir do .env.example]
    C -- Sim --> D
    C1 --> D[Sobe o banco]
    D --> E[migrate: migrações + aeroportos<br/>do OurAirports na 1ª vez]
    E --> F[worker: ciclo a cada 15 min]
    E --> G[API]
    G --> H[Painel em localhost:8501]
    I[scripts/stop.sh] --> J[Para tudo; os dados ficam]
```

## Primeira vez

1. Instale o [Docker Desktop](https://www.docker.com/products/docker-desktop/) para Mac com
   chip Apple e abra o app.
2. Na pasta do projeto, rode `scripts/start.sh`. A primeira subida baixa as imagens e o
   cadastro de aeroportos e leva alguns minutos.
3. Abra o painel em http://localhost:8501.

O `.env` é criado sozinho na primeira vez, com `PROVIDER=simulator`. Enquanto for assim, os
voos são os cenários fictícios da Vueling do simulador.

## Dia a dia

- `scripts/start.sh` sobe tudo. O monitor só coleta enquanto estiver no ar (Q13).
- `scripts/stop.sh` para tudo. Os dados ficam guardados para a próxima vez.
- Com o Mac desligado ou dormindo não há coleta; essas lacunas são aceitas (Q14).

## Modo demo do simulador

No ritmo normal (ciclo a cada 15 min), o primeiro alerta simulado aparece uns 30 min depois
de subir, e todos os cenários aparecem em cerca de 1 h. Para ver tudo em poucos minutos, ponha
no `.env`:

```
SIMULATOR_HEAD_START_MINUTES=20
POLLING_INTERVAL_MINUTES=1
```

Rode `scripts/stop.sh` e `scripts/start.sh`. O primeiro alerta aparece em uns 6 min, e todos
aparecem em cerca de 30 min. Para voltar ao normal, ponha `0` e `15`.

Para ver se a API está no ar, abra `localhost:8000/health`, que responde `{"status": "ok"}`. O
estado do monitor fica em `localhost:8000/summary`: voos acompanhados, alertas ativos, horário
e resultado do último ciclo.

## Usar o Flightradar24

1. No `.env`, preencha `FR24_API_TOKEN` e deixe `FR24_ENV=sandbox`. O token de sandbox usa o mesmo endereço e
   devolve dados fixos, sem custo.
2. Confira a conexão sem gravar nada:
   `docker compose run --rm worker python -m app.providers.fr24.check`.
   Ele mostra quantos voos vieram e como cada um foi lido.
3. Se estiver ok, troque para `PROVIDER=flightradar24` e rode `scripts/start.sh` de novo.
4. Para dados reais: token de produção e `FR24_ENV=production`. Cada ciclo faz uma chamada
   de posições ao vivo e os resumos em lotes de 15 voos; a trilha completa só é pedida quando
   há suspeita de diversão (no máximo 20 por ciclo).

O `.env` nunca vai para o GitHub. `AEROAPI_KEY` fica para o pacote 6 (conferência).

## Se algo der errado

- **Porta 5432 ocupada:** já existe um PostgreSQL rodando no Mac. Pare ele ou mude a porta do
  serviço `db` no `docker-compose.yml`.
- **Aeroportos não carregaram:** sem internet na primeira subida, o sistema sobe assim mesmo e
  tenta de novo na próxima. Para forçar: `docker compose run --rm migrate python scripts/load_airports.py`.
- **Ver o que o worker está fazendo:** `docker compose logs -f worker`.
