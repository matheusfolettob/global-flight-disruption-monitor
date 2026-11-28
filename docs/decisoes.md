# Registro de decisões

Decisões de produto e técnicas tomadas pelo Matheus. Cada uma tem um código (`D1`, `D2`...)
para ser citada em código, PRs e documentos. Quando uma decisão mudar, atualize a linha e
registre a data.

## Rodada 1 · 28/11/2026

### Escopo e operação

| # | Decisão | Escolha | Situação |
| --- | --- | --- | --- |
| D3 | Para quem é o monitor | Uso pessoal e estudo | Decidida |
| D4 | Orçamento mensal (dados + infraestrutura) | Até US$ 20/mês | Decidida |
| D5 | Quais voos o MVP monitora | Companhias específicas (lista a definir) | Decidida |
| D6 | GitHub Actions (CI) | Seguir sem CI; testes e lint rodam localmente com `scripts/check.sh` | Decidida |
| D7 | PR 1 | Mesclado | Decidida |
| D14 | Frequência de atualização | 15 minutos para todos os voos | Decidida |
| D25 | Quando ir para a AWS | Depois do MVP local estável; EC2 + RDS | Decidida |

### Detecção

| # | Decisão | Escolha | Situação |
| --- | --- | --- | --- |
| D8 | O que dispara uma diversão possível | Critério moderado | Decidida |
| D9 | O que confirma uma diversão | Provedor OU pouso observado em outro aeroporto | Decidida |
| D10 | Valores dos thresholds | Calibrar só depois de testar com dados reais | Decidida |
| D11 | Como mostrar a confiança | Faixas baixa / média / alta | Decidida |
| D12 | Retorno à origem no MVP | Sim, mesmo fluxo, com rótulo próprio | Decidida |
| D13 | Quando descartar uma hipótese | Sem regra elaborada por enquanto; descarta só se pousar no destino planejado | Aberta (adiada) |

### Ciclo de alertas

| # | Decisão | Escolha | Situação |
| --- | --- | --- | --- |
| D15 | Fonte do horário real de pouso | Só o provedor (a trajetória não define pouso) | Decidida |
| D16 | Pouso nunca informado | Encerra 3 horas após o último dado recebido do voo | Decidida |
| D17 | Quando o dado vira "desatualizado" no painel | — | Aberta (precisa de explicação) |

### Provedor, dados e painel

| # | Decisão | Escolha | Situação |
| --- | --- | --- | --- |
| D1 | Fornecedor de dados | Flightradar24 Explorer (US$ 9/mês) como fonte principal; AeroAPI Personal para conferência; Wingbits depois | Decidida (28/11) |
| D2 | Testar o plano gratuito do AeroAPI antes de assinar | AeroAPI Personal entra como conferência do Flightradar24; contas criadas quando o simulador estiver pronto (Q2) | Decidida (28/11) |
| D18 | Identificação de voos com codeshare | Rever quando houver dados reais | Adiada |
| D19 | Retenção de dados | Guardar tudo por enquanto | Decidida |
| D20 | Cadastro de aeroportos | OurAirports | Decidida |
| D21 | Canais de aviso além do painel | Só o painel no MVP | Decidida |
| D22 | Acesso ao painel | Sem login localmente; senha ou token simples na AWS | Decidida |
| D23 | Fuso dos horários no painel | UTC | Decidida |
| D24 | Metas de SLA e escala | Não agora | Adiada |

## Impacto no código

- **D6:** o workflow `.github/workflows/ci.yml` foi removido. Antes de abrir um PR, rode
  `scripts/check.sh`.
- **D9:** a diversão é confirmada pelo sinal do provedor ou quando as posições mostram a
  aeronave no solo junto a outro aeroporto. Nesse segundo caso o evento vai para `confirmed`,
  com o aeroporto `observed`.
- **D15:** `landed` e o horário real do pouso vêm apenas do provedor. Um evento confirmado
  pelo pouso observado fica `confirmed` até o provedor informar o pouso, ou até o encerramento
  por falta de dados (D16).
- **D11:** `app.domain.models.confidence_band()` converte a confiança em baixa, média ou alta.
- **D12:** `return_to_origin` já é um tipo de evento próprio.
- **D16:** `app.detection.engine.expire_stale()` encerra eventos sem pouso informado 3 horas
  após o último dado (`STALE_EVENT_TIMEOUT_MINUTES`).
- **D4 x D1:** o AeroAPI Standard (mínimo de US$ 100/mês) não cabe no orçamento de US$ 20.
  A escolha do provedor precisa considerar isso.

## Rodada 2 · 28/11/2026

As respostas completas estão no [formulário do MVP local](https://claude.ai/artifact/43qDmLJ6JG7hE8Qeb4J6W6)
e no Documento Mestre. As que mudam o código, por enquanto:

- **Q4 e Q5:** começar com uma companhia, a Vueling. **Q6:** voos domésticos e internacionais.
  Os cenários do simulador ainda usam aeroportos brasileiros; a troca para a malha da Vueling
  fica para um próximo PR.
- **Q7:** pouso fora do plano que depois segue ao destino planejado não conta. Se o evento foi
  confirmado só pelo pouso observado (sem sinal do provedor) e o voo pousa no destino planejado,
  ele é descartado (`dismissed`). Cenário `parada_e_segue` no simulador.
- **Q9:** alternado candidato só entre aeroportos grandes e médios do OurAirports (vale para a
  carga de aeroportos, D20).
- **Q18:** o painel mostra "atualizado há X min" e destaca acima de 30 min.
- **Q1:** Flightradar24 Explorer como fonte principal e AeroAPI Personal como conferência
  (ver D1). A antena Wingbits fica para depois. **Q3:** teto de gasto ainda não é necessário.
