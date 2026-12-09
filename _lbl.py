import io
p = "/home/dev/novel-rag/dashboard/index.html"
s = io.open(p, encoding="utf-8").read()
s2 = s.replace("label:'" + "切分章节" + "'", "label:'" + "场景切分" + "'")
io.open(p, "w", encoding="utf-8").write(s2)
print("changed" if s2 != s else "no-change")
