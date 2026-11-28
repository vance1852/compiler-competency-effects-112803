# 康复带教凭据语言的借用与跨课兑现

这里保存用于办公室和课堂联调的虚构数据。samples/lesson.txt 是源文本，samples/records.json 是配套输入，样本编号和所有动作均为模拟。

## 资料契约

resource 有 shared 和 affine 两类。trace 中的最后字段可能是课段或核定动作，return_late 是离开原班后才到达的回执。award 的 id 引用一份独立的历史凭据。另有 teacher_forms 描述合成课程考核场景。

## 读取资料

使用 Python 3.11 或更新版本，程序只使用标准库。在根目录运行 `python3 -m unittest -v` 检查交接工具和样本。运行 `python3 source_bundle.py` 可查看源行数与输入项，增加 --source 可原样查看源文本。第一个可选位置参数接受另一份具有同样结构的目录。bundle.json 记录源文本和数据文件的 SHA-256。
