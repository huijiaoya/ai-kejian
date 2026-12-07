# 检查真实HTML

## 浏览器脚本

需要Node.js 18+和Playwright；默认使用其Chromium，已有Chrome也可通过 `--browser` 指定。优先复用已有依赖，缺少时在任务目录安装：

```sh
npm install --no-save playwright
npx playwright install chromium
```

执行方式：

```sh
node scripts/check_courseware.cjs courseware.html --out-dir qa --cases cases.json
```

依赖在其他目录时加 `--module-root` 指向包含 `playwright` 的 `node_modules`；浏览器在其他位置时加 `--browser` 指向可执行文件。不要把本机绝对路径写进成品或共享测试文件。

脚本在离线浏览器上下文中打开文件，检查脚本错误、自动HTTP请求、图片加载、320/390/768/1440四种屏宽的横向溢出，并输出桌面和手机首屏截图。断网成功不代表交互逻辑正确，还要传入对应教学状态的操作清单。

## 操作清单

```json
{
  "cases": [
    {
      "name": "改变参数后解释更新",
      "steps": [
        {"op":"setInput","selector":"#quantity","value":"0"},
        {"op":"expectText","selector":"#result","equals":"0"},
        {"op":"click","selector":"#reset"},
        {"op":"expectInputValue","selector":"#quantity","equals":"5"}
      ]
    }
  ]
}
```

每个case重新打开初始文件。支持的操作由 `scripts/check_courseware.cjs` 的分派定义：`click`、`fill`、`setInput`、`press`、`reload`，以及 `expectText`、`expectInputValue`、`expectAttribute`、`expectCount`、`expectVisible`、`expectHidden`、`expectEnabled`、`expectDisabled` 和 `download`。`download` 的 `includes` 数组检查真实导出文本。

使用具体状态的断言，不以固定等待时间充当检查。检查图表时另查实际数据和显示单位，通用脚本无法判断教学语义。

## 按交互选择检查

| 互动 | 至少覆盖的变化 |
|---|---|
| 参数关系 | 初始值、0或边界、改单项不暗改其他项、单位、复位 |
| 多选或预算 | 上限、取消与改选、改选后旧反馈清除、再分析 |
| 分步材料 | 未判断不得揭示、不泄露后续资料、新一轮重新判断、旧判断保留 |
| 状态与记录 | 跨章节保留、导出包含当前真实状态、重置范围、刷新后的行为与说明一致 |

## 查看渲染

打开生成的桌面、手机图，再看所有改变过的章节；不要只读检查JSON。通用脚本不能自动识别图文搭配是否合适、人物有没有遮字或教学内容是否正确。

为公众号配图时截实际操作状态，适当保留情境与解释，别为了压缩把关键字缩到不可读。章节很长可以拆图，不能用裁切隐藏错误。

只在用户要求时额外生成公众号HTML、Word与封面。Word需要单独渲染、逐页查看；原稿与配图要对应同一版。

报告检查实际数量与未验证内容。浏览器检查不是课堂研究，不编学生反馈，不把示例已通过的数字复制到新项目。
