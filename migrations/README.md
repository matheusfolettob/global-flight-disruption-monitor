# Migrações (Alembic)

A URL do banco vem da variável `DATABASE_URL`.

```bash
alembic upgrade head                                 # aplica todas as migrações
alembic revision --autogenerate -m "descricao"       # gera uma nova a partir dos modelos
alembic downgrade -1                                 # desfaz a última
```

Os modelos ficam em `app/repositories/models.py` e o desenho está documentado em
[`docs/05-database-design.md`](../docs/05-database-design.md). Revise sempre o arquivo gerado
pelo autogenerate antes de commitar (índices parciais e CHECKs precisam de conferência).
