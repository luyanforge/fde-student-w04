# 指标修订

## 本次修订的指标 ID 清单

38 项指标 ID 全部保留、定义未改（`artifacts/w04/library/metrics.yml`、`catalog.json` 与 W03 checkpoint 一一对应）。本次修订的是指标库的**语义模型声明与维度暂缺登记**，不是指标公式：

- `metrics.yml`：取消 `orders` 语义模型的 `store` 外键声明、`members` 语义模型的 `home_store` 外键声明（门店主表数据暂缺，不为满足外键而误删 1660 条合法订单与 1130 条合法会员）。
- `unresolved.json`（新增）：正式登记 6 个门店相关维度暂缺（`store`、`home_store`、`store__region`、`store__store_name`、`home_store__region`、`home_store__store_name`）。

## 逐项修订前与修订后定义

| 对象 | 修订前 | 修订后 |
| --- | --- | --- |
| 38 项指标定义（`metrics.yml` 的 `metrics` 段、`catalog.json`） | W03 checkpoint 原定义，按合成干净测试库口径 | 未改；指标 ID、公式、单位、来源与约束均沿用，在导入后的 W04 真实库上全部跑通 |
| `orders` 语义模型实体 | `order` 主键、`member` 外键、`store` 外键（要求全部订单门店在门店表） | `order` 主键、`member` 外键；移除 `store` 强制外键，门店维度缺口在 `unresolved.json` 登记 |
| `members` 语义模型实体 | `member` 主键、`home_store` 外键（要求全部注册门店在门店表） | `member` 主键；移除 `home_store` 强制外键，注册门店维度缺口在 `unresolved.json` 登记 |
| 派生模型 `qualified_monthly.sql` | `card_type in ('悦享年卡','家庭季卡')` | 未改；适配器将「悦享卡（年）」别名统一归一为「悦享年卡」后，与业务模型修订后口径一致 |

## 修订依据、来源、原因及适用范围

- 原因：W04 真实数据中，门店主表 `crm_shop.csv` 仅含 403 家旧店，1660 条订单与 1130 条会员引用 2025 年后带字母前缀的新店编码。老周访谈（`artifacts/w04/interviews/lao-zhou-1.json` MSG-09934）确认门店编码规则变更、本次门店主表未含新店，属**数据暂缺**。按任务书第 4 步，数据暂缺不能当零、不能把合法记录当错误隔离，须写进覆盖说明与待补数据清单。
- 依据：`artifacts/w04/profile_report.json`（`reg_shop` 差异）、`docs/w04/data_diagnosis.md` 第二/五节、`docs/w04/model_changes.md`「门店对象覆盖边界」条目、`artifacts/w04/library/unresolved.json`。
- 适用范围：38 项指标计算不依赖门店维度分组，全部有效；涉及按门店或大区维度解读时，须限定在 403 家已覆盖门店，新店对应的订单与会员计入总体金额/订单/人数但不参与门店维度分组，不得把未知门店当成零或归入某个已知大区。
- 一致性核对：在修订后的 `artifacts/w04/library/` 上全量导入 `project-c`，跑 38 项指标（`customer/w04/run_metrics.py`）输出 `38 []`，`project-c/validation.json` 为 `"passed": true`；模型与指标一致性的完整说明见 `docs/w04/model_changes.md` 第三节。
