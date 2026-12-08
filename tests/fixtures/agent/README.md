# Agent 声音夹具

`space-fixture.soundgraph`、`space-fixture-b.soundgraph` 是 M4-06d 的固定短声，用于混响电平与导出时长。

下面五个是 M4-08 文本音效质量轮的工程，都由编辑器自带的合成节点制作，可以在普通画布打开、改参和导出。

| 文件 | 用途 | 关键参数 |
| --- | --- | --- |
| `forge-recipe.soundgraph` | 打铁配方：一次噪声脉冲分两路，短击走高通，金属余响走模态共振 | `metal.decay` 是余响长度（0.05–1.2 秒），默认 0.70 |
| `forge-reference.soundgraph` | 打铁手工参考：两个共振峰 830 / 1290 Hz 加 16% 混响 | `anvil.decay` 0.7、`shimmer.decay` 0.4 |
| `shield-recipe.soundgraph` | 护盾配方：音高与亮度在 0.45 秒内展开，独立持续层垫到 1.9 秒 | 音高包络终点、亮度包络终点、`hold-level` 增益 |
| `shield-recipe-long.soundgraph` | 同一配方的长展开变体：三条包络一起拉到 1.05 秒 | 与短版相同，只有包络时间不同 |
| `shield-reference.soundgraph` | 护盾手工参考，来自 `work/tech-leader-shield/reference.soundgraph`，上一轮已复验 | 只读参考，不作为配方 |

`node --test tests/agent/m4-08-recipes.test.ts` 会打开全部文件，核对模块、参数范围、时长和两段结构。

运行 `npm run dev:editor` 后，在画布打开 `forge-recipe.soundgraph` 并导出 WAV。将金属共振节点的「衰减」改为 1.15 秒，再导出一次。两个自动时长应约为 0.712 秒和 1.162 秒。打开两个护盾配方，分别导出 1.9 秒 WAV。要单独验证增益曲线延长，可以在短版工程中选中 `rise-level` 的包络终点，再按六次 Shift+→。保存重开两个编辑后的工程，再导出以核对结果。

导出配置采用 48 kHz 单声道。持续的 `shield-reference.soundgraph` 用手动 1.5 秒导出。真实基线来源及独立结果见 验收记录。
