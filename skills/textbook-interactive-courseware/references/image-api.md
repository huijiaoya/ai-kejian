# 用户授权的兼容图像API

本脚本适用于用户明确选择兼容图像API且没有更适合的现有调用器时。已有生图工具或技能的调用约束优先；本Skill不固定供应商、服务地址、代理或模型。

## 运行条件

Python 3.10+、Pillow。优先使用环境已安装的运行时；缺少依赖时可在任务虚拟环境安装：

```sh
python -m pip install Pillow
```

认证仅从 `OPENAI_API_KEY` 环境变量读取。基地址由 `--base-url` 或 `COURSEWARE_IMAGE_BASE_URL` 给出，模型由 `--model` 或 `COURSEWARE_IMAGE_MODEL` 给出。基地址应包括服务要求的API前缀，例如 `/v1`。不要在聊天中要求用户再次粘贴已有密钥，也不在命令参数里传密钥。

已有HTTP(S)代理环境变量会由Python网络库继承；脚本不修改系统代理。

## 任务清单

每行一个JSON对象，`out` 是输出目录内的相对文件名。字段仅支持 `out`、`prompt`、`size`、`quality`、`output_format`，未指定的可选字段不发送：

```json
{"out":"shop-scene.png","prompt":"明亮的现代零售门店，成年店长与员工讨论工作目标，人物动作自然，蓝橙点缀，不要文字、商标或水印。","size":"1536x1024","quality":"high","output_format":"png"}
```

提示词单独保存在任务目录。只发送生成所需的虚构场景描述；未经授权不发送学生、真实员工或内部资料。

先执行不联网的参数检查，再执行已获授权的生成：

```sh
python scripts/image_api.py --jobs image-jobs.jsonl --out-dir generated-images --dry-run
python scripts/image_api.py --jobs image-jobs.jsonl --out-dir generated-images
```

每项只发一次生成请求，不自动重试收费请求。`n` 固定为1，多个不同场景分别列任务。服务是否支持某个模型、尺寸或质量以当前服务为准；请求被拒绝时报告状态，不私自换模型或供应商。

## 返回与保存

脚本兼容 `data[0].b64_json`、`data[0].url`，以及图片数据URL。下载图片时不携带API认证头；跨域API重定向被拒绝。保存前由Pillow验证，使用临时文件完成原子替换。

已有图片只有在旁车记录中的请求摘要一致时才复用；同名但请求不同会停止，显式 `--replace` 才允许替换。模型或提示词变更不会静默复用旧图。

生成记录仅存模型、请求摘要、实际尺寸、文件哈希和状态，不存密钥、完整响应或带签名的图片链接。返回的实际尺寸与请求不同会记入记录，不能仍按请求尺寸宣称交付。

部分任务失败时，已保存的成功图片保留。收到响应但保存失败属于未完成，先查明原因，不立刻重发整批。

原始图必须实际查看：人物手部、道具、裁切、风格和文字禁区。最后再压缩并内嵌到HTML；压缩不是新增生图。
