# Global Flight Disruption Monitor

Aplicação para monitorar voos e identificar quando uma aeronave deixa de seguir o destino
previsto (desvio para um aeroporto alternado ou retorno à origem), transformando dados de
provedores externos em eventos normalizados e alertas operacionais num painel.

> **Princípio central:** distinguir claramente uma diversão *possível/inferida* de uma
> diversão *confirmada*. Um aeroporto alternativo inferido é sempre exibido como
> "destino estimado", nunca como fato.

## Escopo do MVP

- Uso pessoal, rodando localmente; orçamento de até US$ 20/mês ([decisões](docs/decisoes.md)).
- Ingestão periódica (a cada 15 min) a partir de um provedor ou do simulador.
- Normalização para um modelo canônico interno, independente de fornecedor.
- Detecção de diversões possíveis e confirmadas, com evidências e grau de confiança.
- Um alerta por ocorrência, atualizado de forma idempotente:
  **Possível → Confirmada → Pouso detectado → Encerrada** (30 min após o horário real do pouso).
- Persistência do evento e do histórico; dashboard com alertas ativos e histórico.

Detalhes completos em [`docs/`](docs/README.md). Decisões tomadas: [`docs/decisoes.md`](docs/decisoes.md).

## Stack

| Camada | Tecnologia |
| --- | --- |
| Backend/API | Python 3.12 + FastAPI |
| Interface | Streamlit |
| Banco | PostgreSQL + SQLAlchemy + Alembic |
| Validação | Pydantic |
| HTTP | HTTPX |
| Agendamento | APScheduler |
| Ambiente local | Docker + Docker Compose |
| Testes | Pytest (+ Ruff para lint) |

Arquitetura: monólito modular em containers; evolução futura para AWS
(EC2, RDS, S3, CloudWatch, Secrets Manager) sem reescrever a lógica central.

## Estrutura

```
app/
├── api/           # FastAPI e rotas
├── core/          # configuração, logging e utilitários
├── domain/        # modelo canônico e regras de domínio
├── providers/     # adapters de provedores e simulador
├── ingestion/     # coleta e agendamento (worker)
├── detection/     # regras e inferência de diversões
├── alerts/        # ciclo de vida dos alertas e idempotência
├── repositories/  # persistência
└── dashboard/     # interface Streamlit
migrations/        # Alembic
tests/             # Pytest
docs/              # documentação do projeto
scripts/           # utilitários
```

## Como rodar

### No Mac, com um comando

Com o Docker Desktop aberto:

```bash
scripts/start.sh   # sobe banco, worker, API e painel
scripts/stop.sh    # para tudo; os dados ficam guardados
```

- Painel: http://localhost:8501
- API: http://localhost:8000/health (documentação interativa em `/docs`)

Passo a passo em [docs/rodar-localmente.md](docs/rodar-localmente.md).

### Localmente (sem Docker)

```bash
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
uvicorn app.api.main:app --reload
```

### Banco e migrações

```bash
alembic upgrade head   # usa DATABASE_URL
```

No Docker Compose, o serviço `migrate` aplica as migrações e carrega os aeroportos a cada subida.

### Testes e lint

O projeto roda sem GitHub Actions ([D6](docs/decisoes.md)). Antes de abrir um PR:

```bash
scripts/check.sh
```

O script roda `ruff check`, `ruff format --check` e `pytest`. Os testes de schema precisam de um
banco descartável em `TEST_DATABASE_URL`; sem ele, são pulados (o script avisa).

## Status

Em construção, por etapas pequenas. Veja o [roadmap](docs/roadmap.md).

Nenhum provedor de dados foi escolhido ainda (FlightAware e Flightradar24 são candidatos).
Até lá, todo o desenvolvimento usa um adapter de simulação; nenhuma capacidade de API externa
é presumida.
