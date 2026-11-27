# 胶片冲洗暗房换槽巡检

小型传统机器学习后端。Isolation Forest 与阈值敏感性。提供台账校验与导入、参数校验与同步计算、结果复核和 CSV 导出。完整业务口径见 [BUSINESS.md](BUSINESS.md)。

## 本地运行

```sh
docker compose up -d --build --wait
curl -fsS http://127.0.0.1:19348/api/health
curl -fsS http://127.0.0.1:19348/api/spec
```

API 默认监听 `127.0.0.1:19348`。接口文档在 `/api/docs`，机器可读规范在 `/api/openapi.json`。数据保存在 SQLite 具名卷中，`docker compose down` 后仍可使用。服务首次启动会装载模拟业务数据。

| 本地演示账号 | 口令 | 权限 |
|---|---|---|
| `analyst@demo.local` | `Demo-2611!` | 导入数据、运行计算、核对结果 |
| `admin@demo.local` | `Demo-2611!` | 分析员权限及结果复核 |
| `viewer@demo.local` | `Demo-2611!` | 查阅来源、已批准的结果并导出 CSV |

## API 工作流

1. `POST /api/auth/login` 接收带 `email`、`password` 的 JSON。后续业务请求通过 `Authorization: Bearer <access_token>` 鉴权。
2. `GET /api/spec` 查看 CSV 列、参数和结果口径。`GET /api/datasets` 查找演示台账，或用 `POST /api/datasets` 提交带 `name`、`csv` 的 JSON。
3. `POST /api/runs` 提交 `dataset_id`、`label` 和可选的 `settings`。响应包含运行 ID 及最终状态。`GET /api/runs/{id}` 返回业务指标、表格或失败原因。
4. 负责人调用 `POST /api/runs/{id}/review`，提交 `decision`（`approved` 或 `rejected`）和 `note`。批准后可通过 `GET /api/runs/{id}/export/{table_key}` 下载业务表。表名和字段从运行结果取得。

## 森林叶覆盖排单

复测位不够时，只在当前档越线批的主条之间派单。冻结的 256 棵隔离树即“当次森林”，主条控制条在每棵树落到的叶节点即“叶子”，叶标识为 `(树号, 树内叶节点号)`，同一棵树落到同一叶只算一次。排单让入选主条覆盖的叶子最多，各工位不超名额，覆盖数打平时沿用回查单原顺序。

1. `PUT /api/runs/{id}/dispatch/publish` 由分析员提交 `caps`（各工位复测名额，正整数；缺省工位不限）。每次按当前占位重新贪心计算并发布。
2. `GET /api/runs/{id}/dispatch/board` 查看整版回查清单（只读，不产生占位）：入选单、跳过原因、各工位名额占用与叶覆盖率。
3. `POST /api/runs/{id}/dispatch/orders/{change_id}/accept` 由接单工位接单。未接单主条可随重排改变；已接单主条保留原主条占位、其叶子始终计入覆盖且不参与重排。并发接单冲突返回 409，重试不重复占位，调用方按新占位重取看板。
4. `POST /api/runs/{id}/dispatch/late` 补录迟到控制条，沿用运行冻结的原模型补算分数与档位，不重新拟合森林；未接单批次可随之重排，已接单批次主条不变。

## 代码与配置

- `backend/src/domain` 实现数据规范、模拟样本和业务算法。
- `backend/src/services` 与 `backend/src/models` 实现台账、计算、用户权限和复核记录。
- `backend/src/routes`、`schemas` 和 `controllers` 提供 FastAPI 接口与输入输出约束。
- `backend/migrations` 和 `backend/scripts` 提供 SQLite 初始化和可重复执行的演示数据装载。

可在 `.env` 中配置 `BACKEND_PORT`、`SEED_DEMO` 和 `JWT_SECRET`。演示账号、默认签名密钥及模拟台账用于本地验证。启用演示数据也可执行 `docker compose exec -T backend python -m scripts.seed_demo`。

## 测试

测试依赖单独列在 `backend/requirements-dev.txt`（含运行时依赖、pytest、httpx）。在 `backend` 目录执行：

```sh
pip install -r requirements-dev.txt
pytest
```

套件覆盖森林叶签名与同树同叶去重、带工位名额的贪心覆盖与打平原顺序、接单占位冻结、并发接单唯一约束、迟到控制条原模型补算，并核对原分析管线的阈值与越阈数不回归。
