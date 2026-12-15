import unittest
from evaluate_analysis_recovery import utc_issue, utc_group_index, group_codes


class TimeTests(unittest.TestCase):
    def test_utc_suffix_and_offset(self):
        z=utc_issue('2021-01-14T02:23:23.000000Z')
        self.assertEqual(z.isoformat(),'2021-01-14T02:23:23+00:00')
        self.assertEqual(z,utc_issue('2021-01-14T03:23:23+01:00'))
        self.assertEqual(z,utc_issue('2021-01-14 02:23:23'))

    def test_exact_boundary_and_no_stored_year_reassignment(self):
        index=[{'stored_year':'2023','issue_utc':'2022-12-31T23:59:23Z'},
               {'stored_year':'2023','issue_utc':'2023-01-01T01:59:23+02:00'},
               {'stored_year':'2023','issue_utc':'2023-01-01T00:00:00+00:00'}]
        normalized=utc_group_index(index,'calendar_month')
        groups,codes,parts=group_codes(normalized,'calendar_month')
        self.assertEqual(groups.tolist(),['2022-12','2023-01'])
        self.assertEqual(codes.tolist(),[0,0,1])
        self.assertEqual([r['stored_year'] for r in normalized],['2023']*3)
        self.assertEqual(len(parts),2)
        self.assertEqual(index[0]['issue_utc'],'2022-12-31T23:59:23Z')

    def test_invalid_timestamps(self):
        for value in ('','garbage','2023-02-29T00:00:00Z','2023-01-01T00:00:00ZZ'):
            with self.subTest(value=value),self.assertRaises(ValueError):
                utc_issue(value)


if __name__=='__main__':
    unittest.main()
