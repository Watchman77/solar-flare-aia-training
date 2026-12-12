import copy
import json
from pathlib import Path
import unittest
import torch
import qualification as q

PLAN=json.loads((q.PROTOCOL/'qualification_inputs.json').read_bytes())
L=PLAN['limits']
K=q.ROOT/'AIA_19C4_Original_Protocol_20261211/scripts/19c4_integrated_gradients_kernel_v2.py'
kernel=q.load_source(K,'kernel_test','0597623dbb80f5265ad4f679ccce6aa3c2ad57309b10bdac9acec0eaf58341d0')
def check(z, args):
    rows=[]
    q.derivatives(z,args,{0,1},L,lambda:None,rows.append)
    return rows

class Tests(unittest.TestCase):
    def test_separable_both_branches_and_zero_mass(self):
        a=torch.ones(2,3,requires_grad=True);b=torch.ones(2,2,requires_grad=True)
        result=check(a.sum(1)+b.sum(1)*0,(a,b))
        self.assertEqual(len(result),4)
        self.assertTrue(all(x['off_pass'] and x['diagonal_pass'] for x in result))
        self.assertEqual(result[1]['diagonal_l1'],0)

    def test_coupling_detected_in_second_branch(self):
        a=torch.ones(2,3,requires_grad=True);b=torch.ones(2,2,requires_grad=True)
        rows=[]
        with self.assertRaisesRegex(ValueError,'slot 0 branch 1'):
            q.derivatives(a.sum(1)+b.sum(1).flip(0), (a,b),{0,1},L,lambda:None,rows.append)
        self.assertEqual(rows[-1]['off_slots'],[dict(slot=1,peak=1.,l1=2.)])

    def test_diagonal_aggregate_and_nonfinite(self):
        x=torch.tensor([[1.,1.],[0.,0.]])
        self.assertFalse(q.metrics(x,2*x,0,L)['diagonal_pass'])
        with self.assertRaisesRegex(ValueError,'nonfinite'):
            q.metrics(x*float('nan'),x,0,L)

    def test_mode_restore_and_state_changes(self):
        m=torch.nn.GRU(2,3,batch_first=True).eval().requires_grad_(False)
        before=q.modes(m);s=kernel.digest(m)
        with self.assertRaisesRegex(RuntimeError,'interrupt'):
            with kernel.backward_gru_backend(m):
                m(torch.zeros(2,3,2))
                raise RuntimeError('interrupt')
        q.frozen(m,before,s,kernel)
        with torch.no_grad():next(m.parameters()).add_(1)
        with self.assertRaisesRegex(ValueError,'state'):
            q.frozen(m,before,s,kernel)

    def test_stop_before_next_vjp(self):
        x=torch.ones(2,2,requires_grad=True)
        calls=[]
        def stop():
            calls.append(1)
            if len(calls)==3:raise RuntimeError('STOP')
        rows=[]
        with self.assertRaisesRegex(RuntimeError,'STOP'):
            q.derivatives(x.sum(1),(x,),{0},L,stop,rows.append)
        self.assertEqual(len(rows),1)

    def test_coverage_rejects_incomplete_and_duplicate(self):
        rows=[dict(chain=g['chain'],batch=g['batch_index'],k=k,branch=branch,output_slot=slot) for g in PLAN['groups'] for k in PLAN['alpha_numerators'] for slot in range(8) for branch in range(2 if g['chain'].startswith('fusion:') else 1)]
        q.verify_coverage(rows,PLAN)
        for bad in (rows[:-1],rows[:-1]+[rows[0]]):
            with self.assertRaisesRegex(ValueError,'incomplete'):
                q.verify_coverage(bad,PLAN)

if __name__=='__main__':unittest.main(verbosity=2)
