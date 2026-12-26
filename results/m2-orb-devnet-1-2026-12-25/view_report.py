"""Static, local reading copy of the result tables."""
import re, html
from pathlib import Path
base=Path(__file__).resolve().parent
def inline(s):
    s=html.escape(s)
    s=re.sub(r'\*\*(.+?)\*\*',r'<strong>\1</strong>',s)
    s=re.sub(r'\[([^\]]+)\]\(([^)]+)\)',lambda m:'<a href="'+m[2]+'">'+m[1]+'</a>',s)
    return s
def convert(doc):
    out=[]
    while doc:
        line=doc.pop(0)
        if not line.strip():continue
        if line.startswith('|'):
            rows=[line]
            while doc and doc[0].startswith('|'): rows.append(doc.pop(0))
            out.append('<div class="scroll"><table>')
            for i,row in enumerate(rows):
                if i==1:continue
                tag='th' if i==0 else 'td'
                cells=[v.strip() for v in row.strip('|').split('|')]
                out.append('<tr>'+''.join('<'+tag+'>'+inline(c)+'</'+tag+'>' for c in cells)+'</tr>')
            out.append('</table></div>')
        elif line.startswith('#'):
            n=len(line)-len(line.lstrip('#'))
            text=line[n:].strip()
            anchor=f' id="p{text[0]}"' if n==2 else ''
            out.append(f'<h{n}{anchor}>{inline(text)}</h{n}>')
        elif line.startswith('- '):
            out.append('<ul><li>'+inline(line[2:])+'</li>')
            while doc and doc[0].startswith('- '):out.append('<li>'+inline(doc.pop(0)[2:])+'</li>')
            out.append('</ul>')
        else: out.append('<p>'+inline(line)+'</p>')
    return '\n'.join(out)
style="""
*{box-sizing:border-box} body{margin:0;color:#162e3e;background:#f1f5f7;font:16px/1.74 -apple-system,BlinkMacSystemFont,'Apple SD Gothic Neo',sans-serif;word-break:keep-all}
main{max-width:1030px;margin:0 auto;background:white;padding:54px clamp(16px,5vw,74px) 100px}header{color:#096f66;font-size:.83rem;letter-spacing:.08em;font-weight:bold}
h1{margin:.35em 0 .85em;line-height:1.28;font-size:clamp(25px,4vw,38px);letter-spacing:-.034em}
h2{font-size:1.5em;margin:2.7em 0 .7em;border-top:2px solid #162e3e;padding-top:.7em}h3{margin:1.9em 0 .5em;color:#13566b;font-size:1.16em}
h1+p{background:#e8f6f3;padding:18px 23px;border-left:4px solid #087f6e;border-radius:0 6px 6px 0}
p,li{margin:.65em 0} a{color:#006960;text-underline-offset:3px}ul{padding-left:1.25rem}nav{display:flex;flex-wrap:wrap;gap:.4rem 1.25rem;font-size:.9em;border-block:1px solid #dae4e8;padding:.6rem 0;margin:1rem 0 1.6rem}nav a{text-decoration:none;font-weight:600}
.scroll{overflow:auto;margin:1.2em 0}table{border-collapse:collapse;width:100%;font-size:.94rem;font-variant-numeric:tabular-nums;white-space:nowrap}th,td{padding:.7em .85em;text-align:right;border-bottom:1px solid #dbe4ea}th{background:#173949;color:white;font-weight:500}th:first-child,td:first-child{text-align:left}td:first-child{font-weight:600}tr:last-child td{background:#edf8f6}td strong{color:#04665c}
@media print{body{font-size:10pt;background:white}main{padding:0}nav{display:none}table{font-size:8.8pt;white-space:normal}h2,h3{break-after:avoid}p,table,.scroll{break-inside:avoid}h2{margin-top:1em}th{color:#162e3e}.scroll{overflow:visible}}
"""
body=convert((base/'REPORT.ko.md').read_text().splitlines())
body=body.replace('</h1>','</h1><nav><a href="#p1">실험 범위</a><a href="#p2">서명</a><a href="#p3">검증</a><a href="#p4">투표 전송</a><a href="#p5">무결성</a></nav>')
s='<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>leanXMSS · Lighthouse | Apple M2</title><style>'+style+'</style><main><header>LIGHTHOUSE　/　IZAR　·　APPLE M2　/　METAL</header>'+body+'</main></html>'
(base/'REPORT.ko.html').write_text(s)
