import test from 'node:test'
import assert from 'node:assert/strict'
import {compareReports} from '../../frontend/src/state/reportComparison.js'

const metric = (id, date, extra={}) => ({
  file_id:id, date, metric:0, name:'TG', value:'1.5', unit:'mmol/L',
  comparable:true, source:{page:1}, ...extra
})

test('comparison orders only selected same-unit confirmed values without modifying inputs', ()=>{
  const rows=[metric('b','2026-05-01'),metric('x','2026-04-01'),metric('a','2026-01-01')]
  const result=compareReports(rows,['a','b'])
  assert.deepEqual(result.series[0].map(m=>m.file_id),['a','b'])
  assert.deepEqual(result.separate,[])
  assert.equal(rows[0].file_id,'b')
})

test('a trend requires distinct dates, known provenance and matching units',()=>{
  for (const extra of [{date:null},{date:'2026-01-01'},{unit:'mg/dL'},{source:{}},
    {value:'<1.5'},{comparable:false},{name:'GLU'}]) {
    const result=compareReports([metric('a','2026-01-01'),metric('b','2026-02-01',extra)],['a','b'])
    assert.equal(result.series.length,0)
    assert.equal(result.separate.length,2)
    assert.ok(result.separate.every(m=>m.reason))
  }
})
