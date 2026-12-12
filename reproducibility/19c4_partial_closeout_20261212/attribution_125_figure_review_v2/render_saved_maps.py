"""Render frozen 19C4 maps without inference or image overlays."""
import csv
import hashlib
import json
import os
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

OUT=Path(__file__).resolve().parent
os.environ['MPLCONFIGDIR']=str(OUT/'mplconfig')
from matplotlib import colormaps

GATE=OUT.parent
PROD=GATE/'production_attribution_125_draft_v1'
OUTPUT=PROD/'outputs'
RELEASE=GATE/'endpoint_125_partial_release_v1'
FIG=OUT/'figures'
CHANNELS=('94','131','171','193','211','335')
LAGS=('−288','−192','−96')
FEATURES=('MEANGBZ','MEANGAM','MEANGBT','MEANGBH','MEANJZD','TOTUSJZ','MEANALP','MEANJZH','ABSNJZH','SAVNCPP','MEANSHR','SHRGT45','R_VALUE','USFLUX','TOTPOT')
COLORMAP=colormaps['RdBu_r']
FONT_DIR=Path(os.environ['SystemRoot'])/'Fonts'
def font(size,bold=False):
    return ImageFont.truetype(str(FONT_DIR/('arialbd.ttf' if bold else 'arial.ttf')),size)
def read(path):
    return json.loads(path.read_bytes())
def sha(path):
    with path.open('rb') as f:
        h=hashlib.sha256()
        for chunk in iter(lambda:f.read(1048576),b''):h.update(chunk)
        return h.hexdigest()
def require(condition,message):
    if not condition:raise ValueError(message)
def paint(values,limit):
    normal=0.5+0.5*np.asarray(values,dtype=np.float64)/limit
    require(np.isfinite(normal).all() and normal.min()>=-1e-12 and normal.max()<=1+1e-12,'clipped map')
    return Image.fromarray((COLORMAP(normal)[...,:3]*255).astype('uint8'))
def text(draw,x,y,s,size=16,bold=False,color='#132234'):
    draw.text((x,y),str(s),font=font(size,bold),fill=color)
def bar(im,draw,x,y,w,limit,label):
    a=np.tile(np.linspace(-limit,limit,w),(12,1))
    im.paste(paint(a,limit),(x,y))
    text(draw,x,y+15,f'{-limit:.3g}',13)
    text(draw,x+w//2-3,y+15,'0',13)
    text(draw,x+w-48,y+15,f'+{limit:.3g}',13)
    text(draw,x+w+10,y-3,label,13)
def face(record,k):
    d=next(x for x in record['diagnostics'] if x['steps']==k)
    return d
def figure_for(n, case, maps, sides):
    w=1150;h=1290
    im=Image.new('RGB',(w,h),'#f4f6f8');d=ImageDraw.Draw(im)
    text(d,28,20,case['target'],26,True)
    text(d,28,54,f"Target ordinal {n}  |  {case['cohort']}  |  signed attribution to raw logit",16)
    common=max(float(np.abs(a).max()) for v in maps.values() for key,a in v.items() if key.endswith('_0'))
    require(common>0,'zero AIA scale')
    bar(im,d,28,87,300,common,'Shared AIA scale across this target’s models and grids')
    for j,name in enumerate(('aia','fusion')):
        x0=28+j*560
        text(d,x0,132,'AIA-only' if name=='aia' else 'Original AIA + 15-feature SHARP fusion',22,True)
        if name not in maps:
            text(d,x0,191,'Blocked: original companion identity unresolved',17,True,'#963222')
            continue
        record=sides[name]
        text(d,x0,164,f"Frozen decision {record['decision']}  |  calibrated probability {record['probability']:.4f}  |  logit {record['logit']:.4f}",14)
        for ki,k in enumerate((64,256)):
            y0=197+ki*350
            f=face(record,k)
            status='PASS' if f['completeness_pass'] else 'FAIL'
            header=f"{k} steps | completeness {status}: {f['completeness_absolute_error']:.4g} / {f['completeness_limit']:.4g}"
            text(d,x0,y0,header,16,True,'#963222' if status=='FAIL' else '#132234')
            if k==64:
                text(d,x0,y0+23,f"Relative L1 to 256: {f['relative_l1_difference_to_256']:.4g} / 0.10",13)
            tile=77; gap=3; x1=x0+51
            for c,band in enumerate(CHANNELS):
                text(d,x1+c*(tile+gap)+19,y0+45,band+' Å',13)
            for l,lag in enumerate(LAGS):
                text(d,x0,y0+67+l*(tile+gap)+27,lag,14,True)
                for c in range(6):
                    xx=x1+c*(tile+gap); yy=y0+67+l*(tile+gap)
                    im.paste(paint(maps[name][f'{k}_0'][l,c],common).resize((tile,tile),Image.Resampling.NEAREST),(xx,yy))
                    d.rectangle((xx,yy,xx+tile-1,yy+tile-1),outline='#d8dee5')
        if name=='fusion':
            sharp_scale=max(float(np.abs(maps[name][f'{k}_1']).max()) for k in (64,256))
            text(d,x0,903,'SHARP branch  |  same scale for both grids',16,True)
            bar(im,d,x0,929,235,sharp_scale,'Signed attribution')
            for ki,k in enumerate((64,256)):
                y=980+ki*82
                text(d,x0,y,f'{k} steps',13)
                for kcol in range(15):
                    text(d,x0+72+kcol*30,y-1,f'{kcol+1:02d}',10)
                im.paste(paint(maps[name][f'{k}_1'],sharp_scale).resize((450,48),Image.Resampling.NEAREST),(x0+65,y+17))
                for l,lag in enumerate(LAGS):
                    text(d,x0+27,y+18+l*16,lag,11)
            for ln in range(3):
                text(d,x0,1152+ln*18,'   '.join(f'{i+1:02d} {FEATURES[i]}' for i in range(ln*5,ln*5+5)),13)
    text(d,28,1250,'Rows show lag in minutes. Maps are shown on the model grid with no spatial or solar-image overlay.',15)
    im.save(FIG/f'target_{n:02d}.png')
    return common
def main():
    seal=read(OUTPUT/'production_acceptance_seal.json')
    for name,digest in seal['files'].items():
        require(sha(PROD/name)==digest,'production seal mismatch: '+name)
    require(seal['actual_exit_0']==16 and seal['accepted_fresh_gpu_admissions']==16,'incomplete execution receipts')
    group=read(RELEASE/'limited_grouping.json')
    by={}
    for mode in ('worker','review'):
        full=read(OUTPUT/f'{mode}_reconciliation.json')
        by[mode]={(a['model'],a['ordinal']):a for a in group['selected_pairs']}
        require(full['pairs']==len(by[mode])==125 and full['nonconvergent_flags']==1,'reconciliation')
    index={(x['model'],x['ordinal']):x for x in group['selected_pairs']}
    selected={}
    for folder in sorted((OUTPUT/'worker').iterdir()):
        for line in (folder/'selected.jsonl').read_text().splitlines():
            x=json.loads(line); key=tuple(x['pair'])
            require(key not in selected and key in index,'selected scope')
            selected[key]=(x,folder/x['map_file'])
    require(set(selected)==set(index),'selected order or coverage')
    FIG.mkdir()
    rows=[]; stats=[]; target_rows=[]
    for n in range(66):
        sides={}; maps={}
        for name in ('aia','fusion'):
            key=(name,n)
            if key not in selected:continue
            record,path=selected[key]
            require(sha(path)==record['file_sha256'],'NPZ file pin')
            with np.load(path,allow_pickle=False) as archive:
                names=['64_0','256_0']+(['64_1','256_1'] if name=='fusion' else [])
                require(set(archive.files)==set(names),'NPZ member set')
                arrays={k:archive[k] for k in names}
            for k,value in arrays.items():
                require(value.dtype==np.float32 and value.shape==((3,6,256,256) if k.endswith('_0') else (3,15)) and np.isfinite(value).all(),'map geometry')
                require(hashlib.sha256(value.tobytes()).hexdigest()==record['array_sha256'][k],'array pin')
            sides[name]=record
            maps[name]=arrays
            d64=face(record,64);d256=face(record,256)
            stats.append(dict(ordinal=n,model=name,target=record['target'],cohort=index[key]['frozen_reference']['cohort'],decision=record['decision'],probability=record['probability'],completeness_64=d64['completeness_absolute_error'],completeness_256=d256['completeness_absolute_error'],limit=d64['completeness_limit'],l1_64_to_256=d64['relative_l1_difference_to_256'],pass_64=d64['completeness_pass'],pass_256=d256['completeness_pass'],stability=d64['stability_pass'],flagged=record['nonconvergent']))
        x=index['fusion',n]
        scale=figure_for(n,dict(target=x['target'],cohort=x['frozen_reference']['cohort']),maps,sides)
        target_rows.append(dict(ordinal=n,target=x['target'],figure=f'figures/target_{n:02d}.png',AIA='present' if 'aia' in maps else 'blocked',fusion='present',shared_aia_scale=scale,flagged=any(x['nonconvergent'] for x in sides.values())))
    for name,rows in [('target_figure_index.csv',target_rows),('map_diagnostics.csv',stats)]:
        with (OUT/name).open('x',newline='',encoding='utf8') as f:
            writer=csv.DictWriter(f,fieldnames=list(rows[0]));writer.writeheader();writer.writerows(rows)
    for part,start in enumerate(range(0,66,12),1):
        sheet=Image.new('RGB',(1150,940),'white');d=ImageDraw.Draw(sheet)
        for k,n in enumerate(range(start,min(start+12,66))):
            x=(k%4)*285;y=(k//4)*310
            with Image.open(FIG/f'target_{n:02d}.png') as img:
                img.thumbnail((270,285));sheet.paste(img,(x+5,y))
            text(d,x+8,y+286,f"{n:02d}  {target_rows[n]['AIA']}  "+('flagged' if target_rows[n]['flagged'] else ''),15,True)
        sheet.save(OUT/f'contact_{part}.png')
    with (OUT/'render_receipt.json').open('x',encoding='utf8') as f:
        json.dump(dict(target_figures=66,selected_pairs=125,production_seal_sha256=sha(OUTPUT/'production_acceptance_seal.json'),figure_sha256={p.name:sha(p) for p in FIG.glob('*.png')},source_sha256=sha(Path(__file__)),overlay='none; model grid only',status='rendered, pending visual review'),f,indent=2)
if __name__=='__main__':
    main()
