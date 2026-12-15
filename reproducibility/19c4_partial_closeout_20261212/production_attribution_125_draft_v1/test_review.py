import os
import ast,copy,hashlib,json,unittest
from pathlib import Path
import numpy as np
import attribution_core as core

class Checks(unittest.TestCase):
    def test_kernel_metrics_and_scope(self):
        f=Path(os.environ['AIA_FROZEN_KERNEL']) if 'AIA_FROZEN_KERNEL' in os.environ else Path(__file__).resolve().parents[2]/'AIA_19C4_Original_Protocol_20261211/scripts/19c4_integrated_gradients_kernel_v2.py'
        text=f.read_bytes()
        self.assertEqual(hashlib.sha256(text).hexdigest(),'0597623dbb80f5265ad4f679ccce6aa3c2ad57309b10bdac9acec0eaf58341d0')
        source=ast.parse(text)
        fun=next(x for x in source.body if isinstance(x,ast.FunctionDef) and x.name=='diagnostics')
        ns=dict(np=np)
        exec(compile(ast.Module(body=[fun],type_ignores=[]),str(f),'exec'),ns)
        z=np.zeros((2,1),np.float32); maps={64:(z,),256:(z,)}
        rows=ns['diagnostics'](maps,np.zeros(2),np.array([0.,1.]))
        self.assertTrue(rows[0]['completeness_pass'])
        self.assertFalse(rows[1]['completeness_pass'])
        self.assertTrue(rows[0]['reference_zero_mass'])
        records=[dict(pair=['aia',0],endpoint_ok=True,nonconvergent=True)]
        self.assertEqual(core.reconcile(records,{('aia',0)}),1)
        for bad in ([],records+records,[dict(records[0],pair=['aia',4])]):
            with self.assertRaisesRegex(ValueError,'incomplete'):
                core.reconcile(bad,{('aia',0)})
        with self.assertRaisesRegex(ValueError,'endpoint failure'):
            core.reconcile([dict(records[0],endpoint_ok=False)],{('aia',0)})

    def test_exact_batch_plan(self):
        d=Path(os.environ.get('AIA_PRODUCTION_TEST_ROOT',Path(__file__).resolve().parent)); plan=json.loads((d/'release.json').read_bytes())
        g=json.loads(Path(plan['grouping']).read_bytes())
        self.assertEqual(len(g['selected_pairs']),125)
        self.assertEqual(len(g['groups']),123)
        self.assertEqual(sum(x['pairs'] for x in plan['slices']),125)
        self.assertEqual([i for s in plan['slices'] for i in range(s['start'],s['stop'])],list(range(123)))
        self.assertEqual({x['ordinal'] for x in g['excluded_pairs']},{4,11,12,13,16,20,22})
        approval=d/'execution_release.json'
        if approval.exists():
            note=json.loads(approval.read_bytes())
            self.assertIs(note['authorized'],True)
            self.assertEqual(note['plan_sha256'],hashlib.sha256((d/'release.json').read_bytes()).hexdigest())

if __name__=='__main__':unittest.main(verbosity=2)
