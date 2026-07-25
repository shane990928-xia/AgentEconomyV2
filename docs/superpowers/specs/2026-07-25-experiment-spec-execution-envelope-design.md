# AgentEconomyV2 ExperimentSpec Execution Envelope Design

日期：2026-07-25

状态：Phase 1A implementation target

## 1. 目标

本阶段为 AgentEconomyV2 定义第一个可执行实验契约：严格、版本化、可哈希的 `ExperimentSpec`，并把现有 `RunManifest.experiment_hash` 明确绑定到该 spec 的 canonical SHA-256。

这不是完整 Phase 1。它先解决后续 `EntityRegistry`、policy binding、环境路由、`SyntheticEconomyBuilder` 和 ledger 都共同依赖的问题：一次运行究竟执行哪个实验、使用哪些 seed、采用什么时间线、装配哪些组件，以及这些语义如何被稳定识别。

本阶段必须保持：

1. V1 仓库只读且继续可运行；
2. V2 runtime 继续保持标准库依赖；
3. 现有 kernel API 不做破坏性重写；
4. 不迁移 V1 的单体 simulator、隐式默认或宽松类型转换；
5. 不提交或推送 git 变更。

## 2. 方案选择

### 2.1 采用：schema-first execution envelope

先定义 `ExperimentSpec`、`TimelineSpec`、组件引用和 canonical hash，再让后续 registry/runner/ledger 消费这些稳定 ID。

优点：

- 与总体设计中 Phase 1 的第一项交付一致；
- 为 registry 和 builder 提供明确输入，不需要从运行对象反推配置；
- 可以立即把 run manifest 与完整实验语义绑定；
- 改动小、可独立测试，不引入未定的经济会计语义。

### 2.2 未采用：registry-first

直接修复当前 scheduler 的全 policy 对全 entity、全 proposal 对全 env 的广播问题。

该方案能较快消除现有原型风险，但没有稳定的 component ID、binding 和 schedule 配置来源。registry API 会被迫先发明一套临时配置，再在 `ExperimentSpec` 落地时重做。

### 2.3 未采用：ledger-first cash-transfer vertical slice

直接实现两个主体之间的双分录现金转账和 step transaction。

该闭环必须在 Phase 1 完成前实现，但它依赖 typed entity ID、registry、proposal ownership、账户和 commit 边界。当前一次引入会把四组尚未稳定的契约混在一起，审查和回滚风险过大。

## 3. AgentSociety2 与 V1 的取舍

参考 AgentSociety2 `agentsociety2-v2.8.3`（commit `bcb742716ecaab42a28af2d75d3d604437e77234`）：

- 借鉴 typed config、discriminated step、稳定 ID 和 run/step 分层；
- 后续借鉴窄 `Protocol` 服务注入；
- 不照搬 Pydantic 依赖、全局 singleton registry、动态模块扫描、Ray batching、宽 `kwargs` 或静默重复注册。

V1 只保留配置语义，不保留加载机制：

- 保留 seed、preheat、recorded、analysis burn-in、人口规模和可选择 policy/env 的含义；
- 丢弃约 500 行 flat config 中的隐式 `.get()` 默认、`bool/int/float` 强制转换和 simulator 内硬编码阶段；
- V1 的消费、生产、信贷等成熟机制只作为未来 component ID，不在本阶段导入实现。

## 4. 外部 Schema v1

`ExperimentSpec.to_dict()` 的根结构固定如下。所有字段均必填；空经济通过空集合和零人口显式表达，不依赖缺省值。

```json
{
  "schema_version": 1,
  "experiment": {
    "name": "empty_economy_smoke",
    "seeds": [12345]
  },
  "timeline": {
    "initialization": {
      "build_population": false,
      "initial_matching": false,
      "initial_accounting": false
    },
    "preheat_months": 0,
    "recorded_months": 1,
    "analysis_burnin_months": 0,
    "measurement_months": 1
  },
  "population": {
    "builder": {
      "component_id": "empty",
      "config": {}
    },
    "households": 0,
    "firms": 0
  },
  "groups": {},
  "policy_bindings": [],
  "env_modules": [],
  "schedule": [],
  "metrics": []
}
```

非空 policy binding：

```json
{
  "binding_id": "household.consumption",
  "entity_type": "household",
  "policy_id": "rule_baseline",
  "config": {}
}
```

非空环境模块及调度步骤：

```json
{
  "env_modules": [
    {
      "module_id": "goods",
      "module_type": "goods_market",
      "config": {}
    }
  ],
  "schedule": [
    {
      "type": "env",
      "module_id": "goods"
    }
  ]
}
```

Schema v1 的 schedule 只支持 `type == "env"`。这与当前 kernel 每个 step 清算每个 env 一次的能力一致，也为未来通过 schema version 增加 policy/protocol/accounting/snapshot step 留出明确扩展点。

## 5. 核心类型

新建 `agenteconomy_v2/core/experiment_spec.py`，提供：

- `ExperimentSpecValidationError(ValueError)`；
- `InitializationSpec`；
- `TimelineSpec`；
- `ComponentSpec`；
- `PopulationSpec`；
- `PolicyBindingSpec`；
- `EnvModuleSpec`；
- `EnvScheduleStepSpec`；
- `ExperimentSpec`。

公开入口：

```python
ExperimentSpec.from_dict(data) -> ExperimentSpec
ExperimentSpec.to_dict() -> dict[str, object]
ExperimentSpec.canonical_json() -> str
ExperimentSpec.content_hash() -> str
```

`ExperimentSpec.from_dict()` 是原始配置进入 schema 的唯一受支持入口。嵌套 dataclass 表示已经校验过的值对象，不提供把任意 raw dict 直接塞入构造器的兼容承诺。

所有 dataclass 均 frozen。任意开放的组件 `config` 和 `groups` 内容在构造时递归复制并冻结；`to_dict()` 每次返回新的普通 `dict`/`list`。因此调用方后续修改原始输入或序列化结果，都不能改变已构造 spec 或其 hash。

## 6. 校验契约

### 6.1 结构

- 根对象和所有 typed section 必须是 JSON object；
- typed section 必须精确包含规定字段；
- 缺失字段和未知字段均拒绝；
- `schema_version` 必须是 exact `int` 1，`True` 不得作为 1；
- typed list 必须是 JSON array，不接受 tuple/set/generator；
- initialization flag 必须是 exact bool，不接受 0/1；
- ID/name/metric 必须是非空且无首尾空白的字符串。

### 6.2 数值和时间线

- seed 和月份/count 字段使用 exact integer，拒绝 bool 和 float；
- `seeds` 非空、唯一且保持给定顺序；
- population count 大于等于 0；
- `preheat_months >= 0`；
- `recorded_months > 0`；
- `0 <= analysis_burnin_months <= recorded_months`；
- `measurement_months == recorded_months - analysis_burnin_months`。

### 6.3 组件和顺序

- builder `component_id` 必须有效；
- `binding_id` 唯一；
- `module_id` 唯一；
- metric ID 唯一；
- schedule 中每个 `module_id` 必须引用已声明 env module；
- 每个 env module 在 schedule 中恰好出现一次；
- 空 `env_modules` 必须对应空 `schedule`；
- policy binding、env module 和 schedule 的 list 顺序均属于实验语义。

### 6.4 开放 JSON 配置

`builder.config`、policy/env `config` 和每个 group body 暂不解释经济含义，但必须是有限 JSON object：

- key 必须是字符串；
- value 只能递归包含 `null`、exact bool、exact int、有限 float、string、array 和 object；
- 每个开放 JSON object 的根对象计为第 1 层，任一路径最多包含 128 层 object/array 容器；第 129 层在构造 spec 前拒绝；
- 拒绝 `NaN`、正负 Infinity、bytes、自定义对象、非字符串 key 和循环引用。

未来 registry/component validator 在解析具体 component ID 时负责收紧这些 config。当前层只保证它们可复现、可安全 canonicalize，不使用宽松 coercion。

所有错误统一抛出 `ExperimentSpecValidationError`，消息包含 `$` 起始的字段路径和稳定原因，不泄漏对象 repr。

## 7. Canonical JSON 与 Hash

`canonical_json()` 使用：

```python
json.dumps(
    spec.to_dict(),
    ensure_ascii=False,
    sort_keys=True,
    separators=(",", ":"),
    allow_nan=False,
)
```

`content_hash()` 是该 UTF-8 文本的 SHA-256 hex digest。

语义：

- JSON object 的输入 key 顺序不影响 hash；
- list 顺序影响 hash；
- `1` 与 `1.0` 保持不同 canonical 表达；
- 任意 schema 字段、component ID、config、timeline 或 metric 变化都会改变 hash；
- hash 不包含文件路径、加载时间或运行时对象。

## 8. RunManifest 绑定

现有 `RunManifest` 字段名 `experiment_hash` 保持不变，以免破坏 kernel foundation API 和已有 replay manifest。

在 `agenteconomy_v2/core/manifest.py` 新增：

```python
RunManifest.for_experiment(
    spec,
    *,
    run_id,
    root_seed,
    code_hash="unknown",
    data_hash="unknown",
    policy_hash="unknown",
    metadata=None,
) -> RunManifest
```

工厂必须：

1. 要求 `spec` 是 `ExperimentSpec`；
2. 要求 `root_seed` 是 exact int 且出现在 `spec.seeds`；
3. 把 `experiment_hash` 设置为 `spec.content_hash()`；
4. 复制 metadata mapping，避免直接保留调用方顶层 dict 引用。

增加只读属性 `experiment_spec_hash` 作为语义别名，但 `to_dict()` 继续只写现有 `experiment_hash`，防止同一 manifest 同时保存两个可能分叉的 hash 字段。完整 versioned RunManifest schema 留给后续独立阶段。

直接调用现有 `RunManifest(...)` 的行为保持兼容。

## 9. 数据流

```text
JSON/YAML compiler output
  -> plain dict
  -> ExperimentSpec.from_dict (strict validation + deep freeze)
  -> canonical_json / content_hash
  -> RunManifest.for_experiment (select one declared seed)
  -> existing EventStore.write_manifest
```

本阶段不让 scheduler 直接消费 spec。下一阶段由 runner/registry 根据 component ID 解析实例，并把已经验证的 schedule 装配进 scheduler。

## 10. 测试策略

新增 `tests/test_experiment_spec.py`，覆盖：

1. 最小空经济 round trip；
2. 缺失/未知字段和 schema version；
3. bool-as-int、float-as-int、非有限 JSON；
4. seeds、population 和 timeline 边界；
5. duplicate binding/module/metric；
6. env schedule unknown、missing 和 duplicate reference；
7. 深度 defensive copy 和只读内部状态；
8. canonical key-order independence；
9. list order和任意语义变化影响 hash；
10. 固定 canonical JSON/hash fixture。

扩展 `tests/test_manifest.py`，覆盖 factory hash 绑定、seed membership、bool seed 拒绝、metadata 顶层复制和直接构造兼容。

验证矩阵：

- Python 3.10 全量 V2 tests；
- Python 3.12 全量 V2 tests；
- V1 frozen baseline verifier；
- V1 既有核心测试；
- V1 git tracked status 为空。

## 11. 明确非目标

本阶段不实现：

- YAML parser、自然语言 compiler、默认来源和 dry-run；
- `EntityRegistry`、`PolicyRegistry`、`EnvModuleRegistry` 或 runner；
- scheduler 路由和 policy binding 执行；
- typed entity IDs、typed economic proposals/events；
- ledger、账户、双分录、`StepTransaction`；
- household/person/firm builder 或任何外部数据 adapter；
- labor/goods/IO/fiscal/credit 市场；
- LLM、RL、Ray、Parquet 或数据库 replay。

后续 Phase 1 顺序固定为：

1. registries + policy binding + env router + immutable runtime context；
2. runner 装配 spec 与单步 scheduler；
3. `LedgerService` + `StepTransaction` + 两个已注册主体之间的原子现金转账；
4. Phase 1 全量空经济和 replay/accounting 验收。
