"""FinBERT（ProsusAI/finbert、無料）で英文を強気/弱気に点数化する共通部品。
score = P(positive) - P(negative)  （-1 〜 +1）
モデルは初回だけ Hugging Face から取得し、以後は ~/.cache/huggingface に保存されたものを使う。
"""
import torch
from transformers import AutoTokenizer, AutoModelForSequenceClassification

_MODEL = "ProsusAI/finbert"
_tok = _mdl = None
_dev = "mps" if torch.backends.mps.is_available() else "cpu"


def _load():
    global _tok, _mdl
    if _mdl is None:
        _tok = AutoTokenizer.from_pretrained(_MODEL)
        _mdl = AutoModelForSequenceClassification.from_pretrained(_MODEL).to(_dev).eval()
    return _tok, _mdl


@torch.no_grad()
def score(texts, batch=64, max_len=96):
    """texts のリスト → [(score, 'pos'/'neg'/'neu'), ...]"""
    tok, mdl = _load()
    lab = {i: l.lower()[:3] for i, l in mdl.config.id2label.items()}
    ip = [i for i, l in lab.items() if l == "pos"][0]
    ineg = [i for i, l in lab.items() if l == "neg"][0]
    out = []
    for i in range(0, len(texts), batch):
        enc = tok(texts[i:i + batch], padding=True, truncation=True, max_length=max_len,
                  return_tensors="pt").to(_dev)
        p = torch.softmax(mdl(**enc).logits, -1).cpu()
        for row in p:
            s = float(row[ip] - row[ineg])
            out.append((round(s, 3), lab[int(row.argmax())]))
    return out


if __name__ == "__main__":
    import time
    demo = ["Apple shares jump after record iPhone sales beat estimates",
            "Nvidia stock falls as export restrictions weigh on outlook",
            "Microsoft to hold annual shareholder meeting on Thursday"]
    t0 = time.time()
    for t, s in zip(demo, score(demo)):
        print(s, t)
    t0 = time.time(); score(demo * 200); print(f"600件 {time.time()-t0:.1f}s on {_dev}")
