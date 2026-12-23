"""Search by meaning: turns text into numbers with a small model that runs on this computer.

Nothing is sent anywhere. The model (all-MiniLM-L6-v2, about 90 MB) is downloaded once, the first
time `python -m mnemo.embed --download` runs. Needs: onnxruntime, tokenizers, numpy, huggingface_hub.
"""
import os
import pathlib

MODEL = "all-MiniLM-L6-v2"
REPO = "sentence-transformers/all-MiniLM-L6-v2"
FILES = ("onnx/model.onnx", "tokenizer.json")
DIM = 384
MAX_TOKENS = 256


def model_dir():
    return pathlib.Path(os.environ.get("MNEMO_MODELS") or pathlib.Path.home() / ".mnemo" / "models") / MODEL


def is_ready():
    return all((model_dir() / f).exists() for f in FILES)


def download():
    """Fetch the model once. Returns the folder it is in."""
    from huggingface_hub import hf_hub_download
    for f in FILES:
        hf_hub_download(REPO, f, local_dir=str(model_dir()))
    return model_dir()


class Embedder:
    """Loads the model from disk. Never touches the network."""
    name = MODEL + "/text+description+keywords"  # changing what is embedded changes this, so old entries are redone
    dim = DIM

    def __init__(self):
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer
        if not is_ready():
            raise FileNotFoundError("The model is not downloaded. Run: python -m mnemo.embed --download")
        self.np = np
        self.tok = Tokenizer.from_file(str(model_dir() / "tokenizer.json"))
        self.tok.enable_truncation(MAX_TOKENS)
        self.tok.enable_padding()
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 2
        opts.log_severity_level = 3
        self.session = ort.InferenceSession(str(model_dir() / "onnx" / "model.onnx"), opts,
                                            providers=["CPUExecutionProvider"])
        self.inputs = {i.name for i in self.session.get_inputs()}

    def encode(self, texts):
        """A list of texts in, one unit-length row of numbers per text out."""
        np = self.np
        out = []
        for start in range(0, len(texts), 32):
            enc = self.tok.encode_batch(list(texts[start:start + 32]))
            ids = np.array([e.ids for e in enc], dtype=np.int64)
            mask = np.array([e.attention_mask for e in enc], dtype=np.int64)
            feed = {"input_ids": ids, "attention_mask": mask}
            if "token_type_ids" in self.inputs:
                feed["token_type_ids"] = np.zeros_like(ids)
            tokens = self.session.run(None, feed)[0]
            m = mask[:, :, None].astype(np.float32)
            v = (tokens * m).sum(axis=1) / np.maximum(m.sum(axis=1), 1e-9)  # average over real tokens
            out.append(v / np.maximum(np.linalg.norm(v, axis=1, keepdims=True), 1e-9))
        return np.concatenate(out).astype(np.float32) if out else np.zeros((0, DIM), dtype=np.float32)


def load():
    """The embedder if everything it needs is here, otherwise None. Mnemo then uses word search alone."""
    try:
        return Embedder() if is_ready() else None
    except Exception:
        return None


if __name__ == "__main__":
    import sys
    if "--download" in sys.argv:
        print("Model is in", download())
    print("Search by meaning is", "ready." if load() else "not ready. Run with --download, and check requirements.txt is installed.")
