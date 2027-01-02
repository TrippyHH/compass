"""离线生成零售对照向量。单独安装 numpy、onnxruntime 和 tokenizers。"""

import argparse
import json
from importlib import import_module
from pathlib import Path


def generate(folder: Path, out: Path):
    np = import_module("numpy")
    ort = import_module("onnxruntime")
    Tokenizer = import_module("tokenizers").Tokenizer
    # 使用同一编码器与 CLS 归一化规则生成问题、候选原文的向量，避免在线模型漂移。
    encoder = Tokenizer.from_file(str(folder / "tokenizer.json"))
    opt = ort.SessionOptions()
    opt.intra_op_num_threads = 2
    session = ort.InferenceSession(
        str(folder / "bge.onnx"), opt, providers=["CPUExecutionProvider"]
    )

    def vector(text):
        x = encoder.encode(text)
        args = {
            "input_ids": x.ids,
            "attention_mask": x.attention_mask,
            "token_type_ids": x.type_ids,
        }
        inputs = {i.name: np.asarray([args[i.name]], dtype="int64") for i in session.get_inputs()}
        v = session.run(None, inputs)[0][0, 0]
        assert v.shape == (1024,)
        return (v / np.linalg.norm(v)).round(7).tolist()

    path = Path(__file__).resolve().parents[1] / "tests/memoryops/retail.json"
    cases = json.loads(path.read_text(encoding="utf8"))
    texts = {text for row in cases for text in [row["question"], *(r[2] for r in row["items"])]}
    cache = {text: vector(text) for text in sorted(texts)}
    out.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--model-dir", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    options = parser.parse_args()
    generate(options.model_dir, options.out)
