import base64
import copy
import hashlib
import json
from contextlib import contextmanager
from uuid import uuid4
from pathlib import Path
import unittest
from unittest.mock import patch
import numpy as np
import endpoint as e

@contextmanager
def fixture():
    d=e.HERE / ('fixture_' + uuid4().hex)
    d.mkdir()
    try:
        yield d
    finally:
        for p in d.iterdir():
            p.unlink()
        d.rmdir()

class Gates(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data=e.read(e.RELEASE/'limited_grouping.json')
        cls.index=e.validate_grouping(cls.data)

    def test_group_order_and_slot(self):
        group=self.data['groups'][0]
        pairs=e.selected_slots(group,self.index)
        self.assertTrue(pairs)
        for pair in pairs:
            self.assertEqual(group['slots'][pair['slot']]['target'],pair['target'])
        bad=copy.deepcopy(group)
        bad['slots'][0],bad['slots'][1]=bad['slots'][1],bad['slots'][0]
        with self.assertRaisesRegex(ValueError,'order'):
            e.selected_slots(bad,self.index)
        index=dict(self.index)
        p=pairs[0]
        index[p['model'],p['ordinal']]=dict(p,slot=(p['slot']+1)%len(group['slots']))
        with self.assertRaisesRegex(ValueError,'slot'):
            e.selected_slots(group,index)

    def test_input_missing_and_changed(self):
        with fixture() as tmp:
            p=Path(tmp)/'object'
            b=b'fixture'
            item=dict(local_path=p,sha256=e.sha(b),size=len(b),historical_md5_base64=base64.b64encode(hashlib.md5(b).digest()).decode())
            with self.assertRaises(FileNotFoundError):
                e.image_bytes(item)
            p.write_bytes(b)
            self.assertEqual(e.image_bytes(item),b)
            p.write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError,'changed input'):
                e.image_bytes(item)
            p.write_bytes(b)
            with self.assertRaisesRegex(ValueError,'MD5'):
                e.image_bytes(dict(item,historical_md5_base64='bad'))

    def test_stop_and_limits(self):
        with fixture() as tmp:
            d=Path(tmp)
            e.stop(d)
            (d/'STOP').touch()
            with self.assertRaisesRegex(ValueError,'STOP'):
                e.stop(d)
        with patch.object(e.shutil,'disk_usage',return_value=type('Usage',(),{'free':e.RESERVE})()):
            self.assertIsNone(e.stop_reason(0,899.9,e.OUTPUT_LIMIT,False))
            self.assertEqual(e.stop_reason(0,900,0,False),'wall limit')
            self.assertEqual(e.stop_reason(0,1,e.OUTPUT_LIMIT+1,False),'output limit')
            self.assertEqual(e.stop_reason(0,1,0,True),'STOP marker')

    def test_model_state_includes_weights_and_buffers(self):
        state={'weight':np.array([1],dtype=np.float32),'running_mean':np.array([2],dtype=np.float32)}
        digest=e.state_digest(state)
        self.assertEqual(digest,e.state_digest({k:v.copy() for k,v in state.items()}))
        for k in state:
            modified={n:v.copy() for n,v in state.items()}
            modified[k][0]+=1
            self.assertNotEqual(digest,e.state_digest(modified))

    def test_incomplete_or_duplicate_results_rejected(self):
        with fixture() as tmp:
            file=Path(tmp)/'rows'
            rows=[dict(model=m,ordinal=n) for m,n in self.index]
            for subset,valid in [(rows,True),(rows[:-1],False),(rows[:-1]+[rows[0]],False)]:
                file.write_text(''.join(json.dumps(x)+'\n' for x in subset))
                if valid:self.assertEqual(len(e.records(file,self.index)),125)
                else:
                    with self.assertRaisesRegex(ValueError,'incomplete'):
                        e.records(file,self.index)

if __name__=='__main__':
    unittest.main(verbosity=2)
