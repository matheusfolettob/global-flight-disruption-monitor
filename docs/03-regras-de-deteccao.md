# 03 · Regras de negócio e detecção de eventos (camada técnica)

> Complementa a seção 03 do [arquivo mestre](referencias/arquivo-do-projeto.html).
> Implementação: `app/detection/engine.py`. Parâmetros: `app/detection/config.py`.

## Visão de produto

O motor olha cada voo a cada ciclo e responde três perguntas:

1. **O voo está indo para outro aeroporto?** Primeiro confere se o provedor disse isso. Se não
   disse, olha a trajetória.
2. **Para qual aeroporto?** Se o provedor informou, ou se as posições mostram o avião no solo
   em outro aeroporto, o aeroporto é *confirmado*. Se veio da
   trajetória, é um *destino estimado*, com grau de confiança e a evidência que o sustenta.
3. **Já pousou?** Registra onde e quando, segundo o provedor, e encerra o alerta 30 minutos
   depois do horário real do pouso. Se o provedor nunca informar o pouso, o alerta encerra
   3 horas depois do último dado do voo.

Uma espera ou circuito perto do aeroporto, sozinha, não gera alerta. Um voo que parecia
desviar mas pousa no destino planejado tem a hipótese descartada.

## Como o motor funciona

`evaluate(snapshot, track, airports, current, now, post_landing_window_minutes)` é uma função
pura. Recebe o snapshot mais recente, as posições recentes, o cadastro de aeroportos e o evento
atual do voo (se houver), e devolve o evento atualizado e os motivos da mudança. Rodar de novo
com a mesma entrada não muda nada, ou seja, é idempotente.

### Regras, em ordem

| # | Regra | Resultado |
| --- | --- | --- |
| 1 | Provedor marca diversão (`provider_reports_diversion`) ou informa destino diferente do planejado | `confirmed`, candidato `observed`, confiança 1.0 (D9) |
| 2 | Trajetória se afasta do destino planejado e está alinhada com outro aeroporto | `possible`, candidato `inferred`, confiança calculada |
| 3 | Aeronave no solo junto a outro aeroporto, pelas posições (pouso observado) | `confirmed`, candidato `observed`, confiança 1.0 (D9), **sem** marcar pouso nem horário (D15) |
| 4 | Provedor informa pouso fora do destino planejado | `landed`, com aeroporto e horário reais do provedor (D9, D15) |
| 5 | Pouso no destino planejado de um evento só inferido, ou confirmado só pelo pouso observado (sem sinal do provedor) | `closed`, motivo `dismissed` (D13; Q7: parada que segue ao destino não conta) |
| 6 | Passaram `POST_LANDING_WINDOW_MINUTES` desde o horário real do pouso | `closed`, motivo `post_landing_window_elapsed` |
| 7 | Evento sem pouso informado, `STALE_EVENT_TIMEOUT_MINUTES` (180) após o último dado | `closed`, motivo `no_landing_reported` (D16), via `expire_stale()` |

A confiança aparece no painel em faixas (D11, `confidence_band()`): abaixo de 0,6 é **baixa**,
de 0,6 a 0,8 é **média**, e a partir de 0,8 é **alta**. Os limites são provisórios.

Se o candidato for o aeroporto de origem, o tipo do evento é `return_to_origin`. Caso
contrário, é `diversion`.

### Regra 2 em detalhe: inferência pela trajetória

Dispara quando, na janela das últimas `trend_window_minutes` posições em voo:

- a distância ao destino planejado cresce a cada amostra (o que não acontece num circuito de
  espera);
- o crescimento total é de pelo menos `min_receding_nm`;
- a aeronave não está mais na saída do aeroporto de origem.

O candidato é o aeroporto, dentro de `candidate_max_distance_nm`, do qual a aeronave está se
aproximando e cujo rumo difere no máximo `candidate_max_bearing_offset_deg` do rumo da
aeronave. Quando mais de um se encaixa, o alinhamento pesa mais que a proximidade. A
confiança parte de `base_inferred_confidence`, sobe com o afastamento e o alinhamento, e tem
teto em `max_inferred_confidence`.

### Garantias

- **Estados não regridem:** `possible → confirmed → landed → closed`.
- **Um candidato inferido nunca substitui um informado pelo provedor.**
- **Pouso e horário real só do provedor** (D15). A aeronave no solo junto a outro aeroporto
  confirma a diversão (D9), mas não define o pouso nem o horário.
- **Confirmação tardia:** se o provedor confirma depois do pouso, o evento ganha `confirmed_at`
  e o primeiro sinal do provedor (`provider_signal_*`), sem mudar o horário de encerramento,
  que continua contado a partir do pouso real.
- **Evidências não se repetem:** a mesma evidência (tipo e aeroporto) entra uma vez só, mesmo
  com o voo avaliado a cada ciclo.

## Resultado nos cenários do simulador

Avaliando a cada minuto (`tests/test_detection.py`):

| Cenário | Primeira detecção | Sinal do provedor | Encerramento |
| --- | --- | --- | --- |
| Rota normal | nenhuma | — | — |
| Espera e retoma | nenhuma | — | — |
| Desvio para alternado | t=44 (pelo provedor) | t=44 | t=80 (pouso t=50 + 30) |
| Retorno à origem | t=26, possível (trajetória) | t=33 | t=76 |
| Troca de alternado | t=46, LEZG inferido; muda para LEBB em t=58 | t=85 | t=128 (pouso t=98 + 30) |
| Confirmação tardia | t=51, LERS inferido; no solo em t=56 vira `confirmed` (D9) | t=76 (após o pouso) | t=86 (pouso t=56 + 30) |
| Parada e segue | t=51, LERS inferido; no solo em t=56 vira `confirmed` | nenhum | t=100, descartado ao pousar em Barcelona (Q7) |

Com polling de 15 minutos, os testes confirmam que todos chegam ao mesmo resultado final
(aeroporto, tipo e horário de encerramento) e que os cenários sem diversão continuam sem
alerta.

## Pendências

- **Thresholds provisórios:** os valores de `DetectionConfig` foram calibrados só com o
  simulador. Serão calibrados depois do teste com dados reais (D10).
- **Plano de voo:** alternados do plano ainda não entram na escolha do candidato. Quando o
  provedor confirmar que fornece esse dado, podem virar desempate (evidência
  `flight_plan_alternate`).
- **Dados contraditórios entre provedores:** o motor hoje recebe um snapshot por vez. A
  conciliação entre provedores fica para quando houver mais de um.
- **Perda temporária de posição:** a janela exige pelo menos 3 posições em voo. Lacunas grandes
  apenas atrasam a inferência; não geram falso positivo.
