# Roadmap de implementação

Os pacotes do MVP local, com fluxograma de cada um, estão em [escopos.md](escopos.md).

Ordem definida no arquivo mestre: contratos internos, simulador e testes antes de qualquer
integração real com provedor. Cada etapa vira um ou mais pull requests pequenos.

1. **Esqueleto do repositório** — estrutura de pastas, configuração, Docker Compose
   (api, worker, dashboard, db), CI com lint e testes, `/health`. *(feito)*
2. **Modelo canônico e schema** — entidades Pydantic (Flight, FlightSnapshot, FlightPosition,
   Airport, FlightEvent, Alert, Provider, IngestionRun), modelos SQLAlchemy e primeira
   migração Alembic ([Documento 05](05-database-design.md)). *(feito)*
3. **Adapter simulador** — interface de provedor e simulador com trajetórias de teste:
   rota normal, espera/circuito, aproximação a alternado, retorno à origem e troca de
   aeroporto candidato. *(feito, ver [simulador.md](simulador.md))*
4. **Motor de detecção** — regras de diversão possível/confirmada com evidências e confiança;
   thresholds configuráveis (os valores finais dependem de dados reais).
   *(feito, ver [03-regras-de-deteccao.md](03-regras-de-deteccao.md))*
5. **Ciclo de alertas idempotente** — chave de ocorrência, promoção de estado sem duplicidade,
   encerramento 30 min após o horário real do pouso, recuperação após reinício. *(feito, `app/alerts/cycle.py`)*
6. **API** — `/summary`, `/alerts` (ativos e histórico, com filtros) e `/alerts/{id}`. *(feito)*
7. **Dashboard** — alertas ativos, detalhe com trajetória e linha do tempo, histórico. *(feito)*
8. **Provedor real** — primeiro o adapter do Flightradar24 Explorer (fonte principal), depois o
   do AeroAPI Personal (conferência), conforme D1. Wingbits fica para depois.
9. **AWS** — implantação (Documento 09).

## Decisões em aberto

Fornecedor de dados, disponibilidade de plano de voo/alternados, status explícito de diversão,
thresholds de detecção, universo de voos monitorados, validade dos 15 min no contrato,
retenção, fonte do horário real de pouso, chave de identidade/codeshare e metas de SLA.
Não codificar nenhuma suposição sobre esses pontos como fato.
