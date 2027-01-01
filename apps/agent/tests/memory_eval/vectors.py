"""本地评测专用的中文向量基线。只接收本地 ONNX 文件，不连接生产模型。"""

import argparse
import json
from pathlib import Path

QUERIES = {
    "C03": "库存积压 滞销",
    "C04": "华东 11 月净毛利复盘 决策 满减",
    "C05a": "华南中心仓设备检修",
    "C05b": "华南中心仓设备检修",
    "C06": "小程序主阵地 双十一复盘口径",
    "C07": "华东毛利 华北调拨运费上涨",
    "C08": "华东毛利供应商返利 18.5%",
    "C10": "华东 生鲜 满减档位",
}


def main():
    # 仅离线评测安装额外依赖，运行应用不加载本地模型。
    from importlib import import_module

    np = import_module("numpy")
    ort = import_module("onnxruntime")
    parser = argparse.ArgumentParser()
    parser.add_argument("folder", type=Path)
    folder = parser.parse_args().folder
    cases = json.loads(Path(__file__).with_name("cases.json").read_text(encoding="utf8"))
    encoder = import_module("tokenizers").Tokenizer.from_file(str(folder / "tokenizer.json"))
    config = ort.SessionOptions()
    config.intra_op_num_threads = 4
    model = ort.InferenceSession(
        str(folder / "bge.onnx"), config, providers=["CPUExecutionProvider"]
    )

    def vector(text):
        x = encoder.encode(text)
        args = {
            "input_ids": x.ids,
            "attention_mask": x.attention_mask,
            "token_type_ids": x.type_ids,
        }
        inputs = {i.name: np.asarray([args[i.name]], dtype="int64") for i in model.get_inputs()}
        output = model.run(None, inputs)[0][0, 0]
        assert output.shape == (1024,)
        return (output / np.linalg.norm(output)).tolist()

    docs = {k: vector(v["content"]) for k, v in cases["seeds"].items()}
    queries = {
        q: vector("为这个句子生成表示以用于检索相关文章：" + q)
        for q in dict.fromkeys([*QUERIES.values(), *cases["questions"].values()])
    }
    (folder / "vectors.json").write_text(
        json.dumps({"docs": docs, "queries": queries}), encoding="utf8"
    )
    print(
        "C03",
        sorted(
            ((round(float(np.dot(queries[QUERIES["C03"]], v)), 4), k) for k, v in docs.items()),
            reverse=True,
        ),
    )


if __name__ == "__main__":
    main()
