# Telas do painel

O painel fica em http://localhost:8501 e se atualiza sozinho a cada 1 minuto. Todos os horários
estão em UTC (D23). Ele só lê a API; quem grava os dados é o worker.

```mermaid
flowchart LR
    W[Worker grava no banco] --> A[API]
    A -->|/summary| T[Topo: voos acompanhados,<br/>alertas ativos, último ciclo]
    A -->|/alerts?status=active| L[Aba Alertas ativos:<br/>lista + mapa]
    L -->|clique numa linha| D[Detalhe: trilha no mapa,<br/>linha do tempo, evidências]
    A -->|/alerts?status=closed| H[Aba Histórico:<br/>filtro por data e companhia]
    H -->|clique numa linha| D
```

![Aba de alertas ativos com o detalhe aberto](img/painel-ativos.png)

*Imagem tirada com o simulador. O fundo do mapa não carregou nesse ambiente; no Mac, ele
aparece.*

## Aba "Alertas ativos"

- **Topo:** quantos voos o último ciclo recebeu, quantos alertas estão ativos e há quanto
  tempo rodou o último ciclo. Só aparecem alertas; voos sem alerta entram apenas no contador
  (Q20).
- **Lista:** voo, rota planejada, estado, para onde o avião está indo, confiança e há quanto
  tempo chegou o último dado. Acima de 30 minutos sem dado novo, a célula "Atualizado" fica
  laranja (Q18).
- **"Indo para":** traz "confirmado" quando o aeroporto veio do provedor ou o avião foi visto
  no solo lá (D9). Traz "estimado" quando o aeroporto vem só da trajetória. Um estimado nunca
  aparece como confirmado.
- **Confiança:** só para aeroporto estimado, em faixas baixa, média e alta (D11).
- **Mapa ao lado:** posição atual de cada avião (preto) ligada ao aeroporto para onde está
  indo (vermelho se confirmado, laranja se estimado), e o destino planejado (azul).

## Detalhe do alerta

Clique numa linha. Aparecem a trilha no mapa (Q17), a origem, o destino planejado e o
aeroporto candidato. Ao lado ficam os horários (detecção, pouso, saída da lista), a linha do
tempo de cada mudança de estado e as evidências.

## Aba "Histórico"

Alertas encerrados, filtrados por período (padrão: últimos 30 dias) e por companhia (código
ICAO, por exemplo `VLG`). A lista mostra onde o voo pousou e o motivo do encerramento: 30 min
após o pouso, descartado, ou sem pouso informado. Clique numa linha para ver o detalhe.
