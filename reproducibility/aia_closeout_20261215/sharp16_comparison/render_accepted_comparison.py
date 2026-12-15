"""Render accepted summary receipts. No model access or numerical reevaluation."""
import csv
import hashlib
import json
from pathlib import Path
import sys

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.ticker import MaxNLocator

SCOPE = {'primary_cycle25':'Primary 2021–2025','supplementary_2026':'Supplementary 2026'}
ARMS = {'recurrent':'GRU','transformer':'Transformer'}
METHOD = {'region_component':'Region components','calendar_month':'UTC months'}
METRIC = {'average_precision':'Average precision','tss':'TSS','roc_auc':'ROC AUC',
          'brier':'Brier score','log_loss':'Log loss','ece_10':'10-bin ECE'}


def write_csv(path, rows):
    with path.open('w',newline='',encoding='utf-8') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def main(source,seal,out):
    accepted=json.loads(seal.read_text(encoding='utf-8-sig'))
    data={}
    for key in SCOPE:
        raw=(source/(key+'.json')).read_bytes()
        if hashlib.sha256(raw).hexdigest()!=accepted['analysis_hashes'][key]:
            raise ValueError('accepted analysis changed')
        data[key]=json.loads(raw)
    points=[]
    paired=[]
    fields=('n','positives',*METRIC,'tn','fp','fn','tp')
    for key,item in data.items():
        for arm in ARMS:
            points.append(dict(cohort=SCOPE[key],model=ARMS[arm],
                               **{m:item['point'][arm][m] for m in fields}))
        for meth in METHOD:
            u=item['uncertainty'][meth]
            for m in METRIC:
                ci=u['intervals']['transformer_minus_recurrent'][m]
                paired.append(dict(cohort=SCOPE[key],method=METHOD[meth],metric=METRIC[m],
                                   difference=item['paired_difference'][m],
                                   ci_low=ci['ci_low'],ci_high=ci['ci_high'],
                                   interval_status=ci['interval_status'],groups=u['groups'],
                                   positive_groups=u['positive_groups'],
                                   negative_groups=u['negative_groups'],
                                   attempted=ci['attempted'],valid=ci['valid'],undefined=ci['undefined']))
    write_csv(out/'cohort_points.csv',points)
    write_csv(out/'paired_differences.csv',paired)
    plt.rcParams.update({'font.size':10,'axes.spines.top':False,'axes.spines.right':False})
    fig,axes=plt.subplots(2,3,figsize=(13,7.5),constrained_layout=True)
    labels=['Primary · regions','Primary · UTC months','Supplementary · regions',
            'Supplementary · UTC months']
    for ax,(m,name) in zip(axes.flat,METRIC.items()):
        limits=[0.]
        for j,key in enumerate(SCOPE):
            value=data[key]['paired_difference'][m]
            limits.append(value)
            for k,meth in enumerate(METHOD):
                ci=data[key]['uncertainty'][meth]['intervals']['transformer_minus_recurrent'][m]
                y=3-2*j-k
                color='#145a65' if j==0 else '#9a4a29'
                if ci['ci_low'] is None:
                    ax.scatter(value,y,facecolors='none',edgecolors=color,zorder=3)
                else:
                    limits.extend([ci['ci_low'],ci['ci_high']])
                    ax.plot([ci['ci_low'],ci['ci_high']],[y,y],color=color,linewidth=2)
                    ax.scatter(value,y,color=color,zorder=3,s=25)
        span=max(limits)-min(limits)
        ax.set_xlim(min(limits)-.12*span,max(limits)+.12*span)
        ax.set_yticks([3,2,1,0],labels if ax in (axes[0,0],axes[1,0]) else [])
        ax.set_ylim(-.5,3.5)
        ax.axvline(0,color='#747474',linewidth=1,linestyle='--')
        ax.set_title(name,loc='left',fontweight='bold')
        ax.xaxis.set_major_locator(MaxNLocator(nbins=5))
        ax.grid(axis='x',alpha=.16)
    fig.suptitle('Frozen SHARP16 comparison | Transformer minus GRU',fontsize=17,fontweight='bold')
    fig.supxlabel('Lines show paired 95% intervals. Open markers show point estimates with intervals withheld.')
    fig.savefig(out/'paired_intervals.png',dpi=180)
    fig.savefig(out/'paired_intervals.pdf')
    plt.close(fig)
    fig,axes=plt.subplots(2,2,figsize=(10,7.5),height_ratios=[3,1],constrained_layout=True)
    for j,(key,title) in enumerate(SCOPE.items()):
        for arm,color,marker in [('recurrent','#145a65','o'),('transformer','#9a4a29','s')]:
            bins=data[key]['reliability'][arm]
            active=[r for r in bins if r['n']]
            axes[0,j].plot([r['mean_probability'] for r in active],
                          [r['positives']/r['n'] for r in active],color=color,
                          marker=marker,label=ARMS[arm],linewidth=1.4)
            axes[1,j].step([r['bin']/10+.05 for r in bins],[r['n'] for r in bins],
                           where='mid',color=color,label=ARMS[arm])
        axes[0,j].plot([0,1],[0,1],'--',color='#747474',linewidth=1)
        axes[0,j].set(xlim=(0,1),ylim=(0,1),title=title,xlabel='Mean calibrated probability',
                      ylabel='Observed event fraction')
        axes[0,j].legend(frameon=False)
        axes[1,j].set(xlim=(0,1),yscale='symlog',ylim=(0,50000),ylabel='Cases per bin',xlabel='Probability bin')
    fig.suptitle('Reliability on the two archived cohorts',fontsize=16,fontweight='bold')
    fig.savefig(out/'reliability.png',dpi=180)
    fig.savefig(out/'reliability.pdf')
    plt.close(fig)


if __name__=='__main__':
    main(*map(Path,sys.argv[1:]))
