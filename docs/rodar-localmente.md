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

## Chaves dos provedores

Edite o `.env` (ele nunca vai para o GitHub):

- `FR24_API_TOKEN` e `FR24_ENV=sandbox` para validar com o sandbox do Flightradar24; depois
  `FR24_ENV=production` com o token de produção.
- `AEROAPI_KEY` para a conferência pelo AeroAPI.

O adapter do Flightradar24 é o pacote 5 ([escopos](escopos.md)); até ele existir, mantenha
`PROVIDER=simulator`.

## Se algo der errado

- **Porta 5432 ocupada:** já existe um PostgreSQL rodando no Mac. Pare ele ou mude a porta do
  serviço `db` no `docker-compose.yml`.
- **Aeroportos não carregaram:** sem internet na primeira subida, o sistema sobe assim mesmo e
  tenta de novo na próxima. Para forçar: `docker compose run --rm migrate python scripts/load_airports.py`.
- **Ver o que o worker está fazendo:** `docker compose logs -f worker`.
