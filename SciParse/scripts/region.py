"""Inspect only the cited region. Always keep the original parser evidence and the crop."""
import argparse
from contextlib import closing
import json
from pathlib import Path

from sciparse import write_json


def inspect(path, page_number, bbox, out):
    import pypdfium2
    with pypdfium2.PdfDocument(path) as doc, closing(doc[page_number-1]) as page:
        width,height = page.get_size()
        x0,y0,x1,y1 = bbox
        if page_number < 1 or not (0<=x0<x1<=width+.1 and 0<=y0<y1<=height+.1):
            raise ValueError("Check page number and displayed-page bbox against the source")
        out.parent.mkdir(parents=True,exist_ok=True)
        with closing(page.render(scale=2, crop=(x0,max(0,height-y1),max(0,width-x1),y0))) as bitmap:
            bitmap.to_pil().save(out)
        text = None
        if page.get_rotation()==0 and tuple(page.get_bbox())==(0,0,width,height):
            with closing(page.get_textpage()) as layer:
                text = layer.get_text_bounded(x0,height-y1,x1,height-y0)
        meta = {"source":str(path),"page":page_number,"bbox":bbox,"engine":"PDFium",
                "independent_text":text,"preview":str(out)}
        write_json(out.with_suffix(".json"),meta)
        return meta


if __name__=="__main__":
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("pdf",type=Path)
    cli.add_argument("page",type=int)
    cli.add_argument("bbox",nargs=4,type=float)
    cli.add_argument("-o",type=Path,required=True)
    args=cli.parse_args()
    print(json.dumps(inspect(args.pdf,args.page,args.bbox,args.o),ensure_ascii=False))
