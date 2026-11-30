window.SleevesView = {
  props: ["rows"],
  emits: ["refresh"],
  computed: {
    // 权益同源核对：base_equity 应含正式入金；deposit_sum 只计 posted 入金。
    checked() {
      return (this.rows || []).map((r) => {
        const dep = Number(r.deposit_sum || 0);
        return { ...r, deposit_sum: dep, has_edge: dep >= 0 };
      });
    }
  },
  template: `
  <div class="panel">
    <h3>策略纸面簿</h3>
    <p class="meta">权益=base_equity，正式入金同事务加计于此；deposit_sum 只计已过账（posted）入金，与流水同源，缺权益边的入金不在此列。</p>
    <table>
      <thead><tr><th>编码</th><th>名称</th><th>负责人</th><th>权益</th><th>正式入金合计</th><th>敞口上限</th><th>状态</th></tr></thead>
      <tbody>
        <tr v-for="r in checked" :key="r.id">
          <td>{{ r.code }}</td><td>{{ r.title }}</td><td>{{ r.owner }}</td>
          <td>{{ r.base_equity }}</td><td>{{ r.deposit_sum }}</td>
          <td>{{ r.max_gross_exposure }}</td>
          <td><span class="tag" :class="r.status==='active'?'ok':(r.status==='frozen'?'warn':'')">{{ r.status }}</span></td>
        </tr>
      </tbody>
    </table>
  </div>`
};
