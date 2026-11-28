# 05 · Database Design & Data Modeling

> Versão inicial, implementada em `app/domain/` (modelo canônico) e `app/repositories/models.py`
> (tabelas), com a migração `migrations/versions/20261128_0001_schema_inicial.py`.

## Visão de produto

O banco guarda três coisas diferentes, e o desenho mantém essa separação:

1. **O que o provedor disse** (snapshots e posições): nunca é sobrescrito nem misturado com
   inferências.
2. **O que o sistema concluiu** (eventos, evidências, confiança): sempre com a origem da
   conclusão (`observed` ou `inferred`) e o motivo.
3. **O que aparece no painel** (alertas): um por ocorrência, com o horário em que sai da lista
   ativa calculado a partir do pouso real.

Garantias importantes ficam no próprio banco, não só no código: um voo não consegue ter dois
eventos ativos ao mesmo tempo, um evento não consegue ter dois alertas, e um aeroporto candidato
não pode ser gravado sem dizer se foi informado pelo provedor ou inferido.

## Diagrama

```mermaid
erDiagram
    providers ||--o{ flight_external_ids : ""
    providers ||--o{ ingestion_runs : ""
    providers ||--o{ provider_raw_records : ""
    providers ||--o{ flight_snapshots : ""
    providers ||--o{ flight_positions : ""
    airports ||--o{ flights : "origem / destino planejado"
    flights ||--o{ flight_external_ids : ""
    flights ||--o{ flight_snapshots : ""
    flights ||--o{ flight_positions : ""
    flights ||--o{ flight_events : "ocorrências"
    ingestion_runs ||--o{ flight_snapshots : ""
    ingestion_runs ||--o{ provider_raw_records : ""
    provider_raw_records ||--o{ flight_snapshots : ""
    flight_snapshots ||--o{ flight_positions : ""
    flights ||--o{ flight_plans : ""
    providers ||--o{ flight_plans : ""
    flight_events ||--o{ event_evidence : ""
    flight_events ||--o{ event_state_changes : "histórico"
    flight_events ||--o| alerts : "um alerta"
    airports ||--o{ flight_events : "candidato / pouso real"
```

## Tabelas

| Tabela | Finalidade | Chaves e restrições principais |
| --- | --- | --- |
| `providers` | Fornecedores de dados (inclui `simulator`). | `code` único |
| `airports` | Cadastro de aeroportos (ICAO, IATA, coordenadas, fuso). | `icao_code` único; CHECK de latitude/longitude |
| `flights` | Identidade interna do voo. | Único em (`airline_code`, `flight_number`, `operational_date`, `origin_airport_id`) |
| `flight_external_ids` | IDs do voo em cada provedor; um voo pode ter vários. | Único em (`provider_id`, `external_id`) |
| `ingestion_runs` | Cada execução da coleta: início/fim, status, contagens, erros. | Índice em `started_at` |
| `provider_raw_records` | Payload original, **só se o contrato permitir**. `expires_at` aplica a retenção. | CHECK: `payload` ou `storage_uri` |
| `flight_snapshots` | Estado observado do voo num instante: status original do provedor (`provider_status_raw`), flag de diversão (`provider_reports_diversion`), destino informado, horários e pouso real. | Único em (`flight_id`, `provider_id`, `observed_at`), o que torna o reprocessamento idempotente |
| `flight_positions` | Posições (lat/lon, altitude, velocidade, rumo). | Único em (`flight_id`, `provider_id`, `observed_at`) |
| `flight_plans` | Rota arquivada (fixos) e alternados, **só se o provedor enviar**. Alternados nunca confirmam diversão. | Único em (`flight_id`, `provider_id`, `observed_at`) |
| `flight_events` | Ocorrência de desvio ou retorno à origem, com estado, aeroporto candidato, confiança e pouso real. | Ver abaixo |
| `event_evidence` | Evidências que sustentam o evento (append-only). | FK para o snapshot de origem, quando houver |
| `event_state_changes` | Histórico de mudanças de estado, de aeroporto candidato e de confiança. | Índice em (`event_id`, `changed_at`) |
| `alerts` | Representação do evento no painel. | `event_id` único; índice em (`status`, `closes_at`) |

### `flight_events` em detalhe

- **Chave de ocorrência:** (`flight_id`, `occurrence_seq`). A primeira ocorrência de um voo tem
  `occurrence_seq = 1`. Se ela for encerrada e surgir outra no mesmo voo, a nova recebe `2`.
- **Um evento ativo por voo:** índice único parcial em `flight_id` onde `state <> 'closed'`.
  Reiniciar o worker ou reprocessar a mesma resposta não consegue abrir um segundo evento.
- **Estados:** `possible` → `confirmed` → `landed` → `closed`. Estados não regridem
  (`app.domain.models.can_transition`). `closed` também cobre o descarte de uma hipótese
  (`closure_reason = 'dismissed'`, por exemplo um voo que circulou e retomou o destino).
- **Aeroporto candidato:** `candidate_airport_id` sempre vem com `candidate_airport_source`
  (`observed` ou `inferred`). Só `observed` pode ser exibido como destino confirmado.
- **Latência do provedor:** `provider_signal_observed_at` e `provider_signal_received_at`
  registram o primeiro sinal explícito de diversão. Comparados com `detected_at` (inferência por
  trajetória), medem se o provedor avisa durante o voo ou só depois do pouso.
- **Pouso:** o estado `landed` exige `actual_landing_airport_id` e `actual_landing_at`.
  `actual_landing_source` diz se o pouso foi informado pelo provedor (`observed`) ou
  inferido pela trajetória (`inferred`); migração `0002`. Pela decisão D15, hoje só o provedor
  define o pouso.
- **Sem pouso informado:** `closure_reason = 'no_landing_reported'` encerra o evento 3 h após o
  último dado (D16; migração `0002`).
- **Encerramento:** `alerts.closes_at = actual_landing_at + 30 min`
  (`POST_LANDING_WINDOW_MINUTES`), calculado sobre o horário real do pouso, mesmo que a
  informação chegue atrasada.

## Relação com os provedores avaliados

O modelo continua agnóstico de fornecedor, mas cobre o que o
[comparativo de APIs](https://claude.ai/artifact/RSzBr47ahhwx8xre9rVnrB) levantou:

| Situação no provedor | Onde cabe no modelo |
| --- | --- |
| Flag explícita de diversão (ex.: `diverted` no AeroAPI) | `flight_snapshots.provider_reports_diversion` |
| Destino real diferente do planejado (ex.: `destination_icao_actual` no Flightradar24) | `flight_snapshots.reported_destination_airport_id` / `actual_arrival_airport_id` |
| Status em código próprio (ex.: `D`/`R` no Cirium) | `flight_snapshots.provider_status_raw`; o adapter traduz para a flag |
| Voo desviado devolvido com o mesmo ID, ou continuação com outro ID | `flight_external_ids` (vários IDs por voo; um ID nunca aponta para dois voos) |
| Rota arquivada e alternados | `flight_plans` |
| Horários no fuso do aeroporto de diversão | Normalização para UTC no modelo canônico |

## Decisões de modelagem

- **UUID** como chave primária em todas as tabelas, gerado pela aplicação.
- **Timestamps com fuso** (`timestamptz`) em tudo, normalizados para UTC já no modelo canônico
  (há provedores que trocam o fuso para o do aeroporto de diversão). Registros observados guardam o instante na
  origem (`observed_at`) e o de recebimento (`received_at`/`recorded_at`).
- **Enums como texto com CHECK**, em vez de tipos `ENUM` nativos do PostgreSQL, para facilitar a
  evolução por migração.
- **Nomes de constraints padronizados** (`pk_`, `fk_`, `uq_`, `ix_`, `ck_`) para migrações estáveis.
- **Snapshots guardam só valores observados.** Nada inferido entra nessas tabelas.

## Pendências (dependem de decisões em aberto)

- **Identidade de voo e codeshare:** a chave atual é provisória. Ainda falta definir como tratar
  codeshare e mudança de número. `flight_external_ids` já permite vários IDs por voo.
- **Retenção:** prazos de `provider_raw_records`, `flight_positions` e `flight_snapshots`
  dependem do contrato com o provedor.
- **Particionamento de `flight_positions`:** avaliar quando houver volume real.
- **Carga de aeroportos:** a fonte do cadastro ainda precisa ser definida (script em `scripts/`).
