const { page, demo, refresh } = document.body.dataset;
const purple = "#7052ee",
  red = "#ef6c62",
  green = "#19b795",
  amber = "#f3ad43";
const charts = new Map();
const nice = (x) => (x == null ? "—" : Number(x).toLocaleString("zh-CN"));
const decimal = (x, n = 1) => (x == null ? "—" : Number(x).toFixed(n));
function chart(id, opts) {
  const target = document.getElementById(id);
  if (!target || target.clientWidth === 0) return;
  let g = charts.get(id);
  if (g && g.getDom() !== target) {
    g.dispose();
    g = null;
  }
  if (!g) {
    g = echarts.init(target);
    charts.set(id, g);
  }
  g.setOption(
    {
      animation: false,
      textStyle: { fontFamily: "Segoe UI, Microsoft YaHei, sans-serif" },
      ...opts,
    },
    true,
  );
}
const grad = (c) =>
  new echarts.graphic.LinearGradient(0, 0, 0, 1, [
    { offset: 0, color: c + "42" },
    { offset: 1, color: c + "02" },
  ]);
const gridColor = "#eceef6";
function line(id, labels, sets, unit = "", mini = false) {
  const style = { color: "#848da5", fontSize: 11, hideOverlap: true };
  chart(id, {
    grid: mini
      ? { left: 2, right: 2, top: 5, bottom: 2 }
      : { left: 3, right: 15, top: 22, bottom: 6, containLabel: true },
    tooltip: {
      show: !mini,
      trigger: "axis",
      renderMode: "richText",
      confine: true,
      valueFormatter: (x) =>
        x == null ? "—" : decimal(x, Number.isInteger(x) ? 0 : 2) + unit,
    },
    legend: {
      show: sets.length > 1,
      right: 8,
      top: 0,
      icon: "circle",
      itemWidth: 8,
      itemHeight: 8,
    },
    xAxis: {
      show: !mini,
      type: "category",
      data: labels,
      boundaryGap: false,
      axisTick: { show: false },
      axisLine: { lineStyle: { color: gridColor } },
      axisLabel: { ...style, margin: 13 },
    },
    yAxis: {
      show: !mini,
      type: "value",
      min: mini ? "dataMin" : 0,
      minInterval: mini ? 0 : 1,
      axisLabel: { ...style, formatter: "{value}" + unit },
      splitLine: { lineStyle: { color: gridColor, type: "dashed" } },
    },
    series: sets.map(([name, c, data]) => ({
      name,
      type: "line",
      smooth: 0.22,
      showSymbol: !mini && labels.length < 32,
      symbol: "circle",
      symbolSize: 6,
      lineStyle: { width: mini ? 1.8 : 2.6, color: c },
      itemStyle: { color: c, borderColor: "white", borderWidth: 1 },
      areaStyle: sets.length === 1 ? { color: grad(c) } : undefined,
      data,
    })),
  });
}
async function api(path, params = {}, method = "GET", body) {
  const search = new URLSearchParams();
  Object.entries(params).forEach(([k, v]) => {
    if (v !== "" && v != null) search.set(k, v);
  });
  const json = body && !(body instanceof FormData);
  const r = await fetch("/api/" + path + "?" + search, {
    method,
    body: json ? JSON.stringify(body) : body,
    headers: json ? { "Content-Type": "application/json" } : {},
  });
  const res = await r.json();
  if (!r.ok) throw Error(res.message || "请求失败");
  return res.data;
}
const labels = {
  sql_injection: "SQL 注入特征",
  xss: "XSS 特征",
  path_traversal: "路径遍历特征",
  slow: "慢响应",
  server: "服务端错误",
  endpoint: "路径错误",
  frequency: "高频访问",
  automation: "疑似自动化",
  login: "疑似暴力破解",
  client: "客户端错误",
};
const severity = { high: "高危", medium: "中危", low: "低危" };
let seq = 0,
  timer,
  progress;
function icons() {
  lucide.createIcons({
    nameAttr: "data-lucide",
    attrs: { "aria-hidden": "true" },
  });
}
const app = Vue.createApp({
  mixins: window.diagnostics ? [window.diagnostics] : [],
  data: () => ({
    page,
    period: demo === "1" ? "all" : "day",
    start: "",
    end: "",
    grain: "hour",
    units: { minute: "分钟", hour: "小时", day: "天" },
    data: null,
    range: {},
    note: "",
    failure: false,
    loading: false,
    busy: false,
    refreshed: "",
    state: null,
    result: "",
    uploadFormat: "auto",
    formats: [],
    choices: [],
    rootEnabled: false,
    newSource: { name: "", file: "", fmt: "auto" },
    sourceMsg: "",
    templateForm: {
      pattern:
        '$remote_addr - $remote_user [$time_local] "$request" $status $body_bytes_sent "$http_referer" "$http_user_agent" $request_time',
      sample: "",
      name: "",
    },
    sampleResult: null,
    configMsg: "",
    report: "daily",
    source: "",
    sources: [],
    draft: {},
    applied: {},
    logQuery: {},
    audit: [],
    actions: {
      preview: "预览模板",
      template: "保存模板",
      source: "添加来源",
      pause: "切换采集",
      import: "导入日志",
      export: "导出 CSV",
      detect: "执行检测",
      resolve: "解决告警",
      diagnose: "诊断任务",
      review: "诊断复核",
      write: "写入请求",
    },
    checks: {
      partial: "部分时段仅检测服务错误",
      ok: "完成",
      busy: "任务忙，本次跳过",
      limit: "超过检测行数上限",
      error: "检测失败",
    },
    selected: null,
    extra: null,
    modal: "",
    filters: [
      {
        key: "status",
        title: "全部状态",
        values: { open: "未解决", resolved: "已解决" },
      },
      { key: "type", title: "全部类型", values: labels },
      { key: "severity", title: "全部等级", values: severity },
    ],
    levels: { ...severity, resolved: "已解决" },
    types: labels,
    params: { status: "", type: "", severity: "" },
    history: [],
    cursor: "",
    rank: "slow",
    percentiles: { median: "P50", p90: "P90", p95: "P95", p99: "P99" },
  }),
  computed: {
    zone() {
      const n = this.range.offset_minutes || 0;
      return "UTC" + (n ? (n > 0 ? "+" : "") + n / 60 : "");
    },
    metrics() {
      let r = this.data;
      return [
        nice(r.total_requests),
        nice(r.unique_ips),
        decimal(r.avg_response_time),
        decimal(r.error_rate, 2),
      ];
    },
    codes() {
      return (
        (this.data?.codes || this.data?.status_codes)?.category_summary.map(
          (r) => ({
            ...r,
            color:
              { "2xx": green, "3xx": "#508fe6", "4xx": amber, "5xx": red }[
                r.category
              ] || purple,
          }),
        ) || []
      );
    },
    serverCount() {
      return this.codes.find((x) => x.category === "5xx")?.count || 0;
    },
    rankings() {
      let r = this.data;
      return {
        slow: r.response_time.slow_uris,
        error: r.error_rate.high_error_uris,
        traffic: r.bandwidth.top_bandwidth_uris,
      }[this.rank];
    },
  },
  methods: {
    num: nice,
    decimal,
    percent: (x) => (x == null ? "—" : decimal(x, 2) + "%"),
    ms: (x) => (x == null ? "—" : decimal(x) + " ms"),
    bytes(x) {
      if (x == null) return "—";
      let i = 0;
      while (x >= 1024 && i < 4) {
        i++;
        x /= 1024;
      }
      return decimal(x) + " " + ["B", "KiB", "MiB", "GiB", "TiB"][i];
    },
    stamp(t) {
      return t
        ? new Date(Date.parse(t) + (this.range.offset_minutes || 0) * 60000)
            .toISOString()
            .slice(0, 19)
            .replace("T", " ")
        : "—";
    },
    msg(s, bad = false) {
      this.note = s;
      this.failure = bad;
    },
    query() {
      const q = {
        granularity: this.grain,
        source_id: this.source || undefined,
      };
      if (this.period === "custom") {
        if (!this.start || !this.end || this.end <= this.start)
          throw Error("请填写有效的 UTC 起止时间");
        q.start_time = new Date(this.start + "Z").toISOString();
        q.end_time = new Date(this.end + "Z").toISOString();
      } else if (["7", "30", "today"].includes(this.period)) {
        const off = (this.range.offset_minutes || 0) * 60000;
        let now = Date.now();
        q.start_time = new Date(
          this.period === "today"
            ? Math.floor((now + off) / 86400000) * 86400000 - off
            : now - Number(this.period) * 86400000,
        ).toISOString();
        q.end_time = new Date(now).toISOString();
      } else if (this.period === "all") q.scope = "all";
      return q;
    },
    async updateSources() {
      this.sources = await api("data/sources");
      const saved = Number(sessionStorage.getItem("source" + demo));
      this.source = this.sources.some((s) => s.id === saved) ? saved : "";
    },
    chooseSource() {
      sessionStorage.setItem("source" + demo, this.source);
      if (page === "diagnostics") this.alertId = null;
      this.load();
    },
    searchLogs() {
      this.applied = Object.fromEntries(
        Object.entries(this.draft).filter(([, v]) => v !== "" && v != null),
      );
      if (this.applied.method)
        this.applied.method = this.applied.method.toUpperCase();
      this.load();
    },
    clearLogs() {
      this.draft = {};
      this.searchLogs();
    },
    async download() {
      this.busy = true;
      try {
        const r = await fetch(
          "/api/logs/export?" + new URLSearchParams(this.logQuery),
        );
        if (!r.ok) throw Error((await r.json()).message);
        const a = document.createElement("a");
        a.href = URL.createObjectURL(await r.blob());
        a.download = "nginx-logs.csv";
        a.click();
        setTimeout(() => URL.revokeObjectURL(a.href), 10000);
      } catch (e) {
        this.msg(e.message, true);
      } finally {
        this.busy = false;
      }
    },
    pick() {
      this.grain = this.period === "30" ? "day" : "hour";
      if (this.period !== "custom") this.load();
      else {
        seq++;
        if (page === "diagnostics") this.resetBoard();
        this.loading = false;
        this.data = null;
      }
    },
    change(k) {
      this.grain = k;
      this.load();
    },
    async load(paginate = false) {
      const id = ++seq;
      this.loading = true;
      this.note = "";
      if (page === "diagnostics") this.resetBoard();
      try {
        const q = this.query();
        let d;
        if (page === "diagnostics") {
          d = await this.loadBoard(q, id);
        } else if (page === "reports") {
          if (this.report === "daily") {
            for (const k of ["start_time", "end_time"])
              if (q[k] && this.period !== "custom") {
                const ts = Date.parse(q[k]);
                q[k] = new Date(
                  (k === "end_time"
                    ? Math.ceil(ts / 60000)
                    : Math.floor(ts / 60000)) * 60000,
                ).toISOString();
              }
          }
          d = await api("reports/" + this.report, q);
        } else if (page === "operations") {
          d = await api("operations");
          if (document.body.dataset.admin === "1" && d.storage) {
            this.formats = await api("settings/formats");
            try {
              const files = await api("settings/files");
              this.rootEnabled = files.enabled;
              this.choices = files.choices;
            } catch (e) {
              this.sourceMsg = "无法读取日志目录，请检查 NGX_LOG_ROOT 和权限";
            }
          }
          if (document.body.dataset.admin === "1" && d.storage)
            this.audit = await api("data/audit");
        } else if (page === "logs" || page === "anomaly") {
          if (!paginate) {
            this.history = [];
            this.cursor = "";
          }
          if (page === "logs") {
            if (!paginate) {
              this.logQuery = { ...q, ...this.applied };
              if (!this.source) delete this.logQuery.source_id;
            }
            d = await api("logs", { ...this.logQuery, cursor: this.cursor });
            if (id === seq)
              Object.assign(this.logQuery, {
                start_time: d.time_range.start,
                end_time: d.time_range.end,
              });
          } else
            d = await api("anomaly/alerts", {
              ...q,
              ...this.params,
              cursor: this.cursor,
            });
        } else if (this.period === "live") {
          d = await api("dashboard/realtime", q);
        } else
          d = await api(
            page === "dashboard" ? "dashboard/overview" : "performance/summary",
            q,
          );
        if (id !== seq) return;
        this.range = d.time_range || {};
        this.data = d;
        this.refreshed = new Date().toLocaleTimeString();
        await this.$nextTick();
        icons();
        this.paint();
        if (id === 1 && ["#trend", "#errors", "#latency"].includes(location.hash))
          document.getElementById(location.hash.slice(1))?.scrollIntoView();
      } catch (e) {
        if (id === seq) {
          if (e.message.includes("时间点过多") && this.grain !== "day") {
            this.grain = this.grain === "minute" ? "hour" : "day";
            await this.load();
            if (!this.failure)
              this.msg("时间点过多，已切换到" + this.units[this.grain] + "。");
          } else {
            this.msg(e.message, true);
            this.data = null;
          }
        }
      } finally {
        if (id === seq) this.loading = false;
      }
    },
    paint() {
      if (!["dashboard", "performance"].includes(page) || !this.data) return;
      const d = this.data;
      const points = d.distribution || d.error_rate.trend;
      const times = points.map((x) =>
        this.stamp(x.time).slice(
          this.grain === "day" || points.length > 24 ? 5 : 11,
          this.grain === "day" ? 10 : 16,
        ),
      );
      if (page === "dashboard") {
        line("trend", times, [["请求数", purple, points.map((x) => x.count)]]);
        ["count", "ips", "avg_ms", "error_rate"].forEach((key, i) =>
          line(
            "spark" + i,
            times,
            [
              [
                "",
                [purple, "#4184ee", green, red][i],
                points.map((x) => x[key]),
              ],
            ],
            "",
            true,
          ),
        );
      } else {
        line(
          "errors",
          times,
          [
            ["4xx", amber, points.map((x) => x.rate_4xx)],
            ["5xx", red, points.map((x) => x.rate_5xx)],
          ],
          "%",
        );
        line(
          "bandwidth",
          times,
          [
            [
              "传输量",
              purple,
              d.bandwidth.trend.map((x) =>
                x.bytes == null ? null : x.bytes / 1024,
              ),
            ],
          ],
          " KiB",
        );
        const bins = d.response_time.distribution;
        chart("latency", {
          grid: { containLabel: true, left: 0, right: 10, bottom: 8, top: 15 },
          tooltip: { trigger: "axis" },
          xAxis: {
            type: "value",
            splitLine: { lineStyle: { color: gridColor } },
          },
          yAxis: {
            type: "category",
            inverse: true,
            data: bins.map((x) => x.range + " ms"),
            axisLine: { show: false },
            axisTick: { show: false },
          },
          series: [
            {
              type: "bar",
              barMaxWidth: 16,
              itemStyle: { color: purple, borderRadius: 4 },
              data: bins.map((x) => x.count),
            },
          ],
        });
      }
      const ok = this.codes.find((x) => x.category === "2xx");
      chart("ring", {
        title: {
          text: this.codes.length ? this.percent(ok?.percentage || 0) : "—",
          subtext: "2xx 成功率",
          left: "center",
          top: "36%",
          itemGap: 5,
          textStyle: { fontSize: 22, color: "#22283f" },
          subtextStyle: { fontSize: 12, color: "#7d8699" },
        },
        tooltip: { trigger: "item" },
        series: [
          {
            type: "pie",
            radius: ["65%", "83%"],
            label: { show: false },
            padAngle: 1.5,
            itemStyle: { borderRadius: 3 },
            data: this.codes.map((x) => ({
              value: x.count,
              name: x.category,
              itemStyle: { color: x.color },
            })),
          },
        ],
      });
    },
    show(title) {
      this.modal = title;
      this.$refs.dialog.showModal();
      this.$nextTick(icons);
    },
    detail(r) {
      this.selected = r;
      this.show(page === "dashboard" ? "路径详情" : "告警详情");
    },
    async manage() {
      this.result = "";
      this.show("数据管理");
      try {
        this.formats = await api("settings/formats");
      } catch (e) {
        this.result = e.message;
      }
      await this.check();
    },
    async previewFile(){
      this.busy=true;
      try{
        const r=await api("settings/files/preview",{},"POST",{...this.newSource,name:this.newSource.name||"preview"});
        this.sourceMsg=[r.time,r.method,r.path,r.status].join(" · ");
      }catch(e){this.sourceMsg=e.message}finally{this.busy=false}
    },
    async manageSource(w) {
      this.busy = true;
      try {
        if (w) {
          await api("settings/pause", {}, "POST", {
            source: w.source,
            paused: !w.paused,
          });
          this.sourceMsg = w.paused ? "已恢复采集" : "已暂停采集，断点已保留";
        } else {
          await api("settings/files", {}, "POST", this.newSource);
          this.newSource = { name: "", file: "", fmt: "auto" };
          this.sourceMsg = "已添加来源";
        }
        await this.load();
      } catch (e) {
        this.sourceMsg = e.message;
      } finally {
        this.busy = false;
      }
    },
    async saveFormat(save) {
      this.busy = true;
      this.configMsg = "";
      this.sampleResult = null;
      try {
        if (save) {
          await api("settings/formats", {}, "POST", this.templateForm);
          this.formats = await api("settings/formats");
          this.configMsg = "模板已保存，可用于导入或添加来源。";
          this.templateForm.sample = "";
        } else
          this.sampleResult = await api(
            "settings/preview",
            {},
            "POST",
            this.templateForm,
          );
      } catch (e) {
        this.configMsg = e.message;
      } finally {
        this.busy = false;
      }
    },
    async check() {
      try {
        this.state = await api("data/status");
      } catch (e) {
        this.result = e.message;
      }
    },
    async upload(e) {
      let file = e.target.files[0];
      if (!file || this.busy) return;
      let body = new FormData();
      body.append("file", file);
      this.busy = true;
      this.result = "正在导入…";
      progress = setInterval(() => {
        if (!document.hidden) this.check();
      }, 2000);
      try {
        let r = await api(
          "data/import",
          { fmt: this.uploadFormat },
          "POST",
          body,
        );
        this.result =
          r.state === "duplicate"
            ? "该文件已导入，未新增记录。"
            : "新增 " +
              r.imported +
              " 条，跳过 " +
              r.skipped +
              " 条，错误 " +
              r.errors +
              " 条";
        if (r.state !== "duplicate") {
          sessionStorage.removeItem("source" + demo);
          await this.updateSources();
          this.period = "day";
          this.grain = "hour";
          await this.load();
        }
      } catch (e) {
        this.result = e.message;
      } finally {
        clearInterval(progress);
        this.busy = false;
        e.target.value = "";
        await this.check();
      }
    },
    async extras() {
      try {
        const q = this.query(),
          groups = [];
        for (const [url, key, title] of [
          ["methods", "method", "请求方法"],
          ["top-ips", "ip", "热门 IP（已脱敏）"],
          ["sources", "network", "来源网段"],
        ]) {
          const res = await api("stats/" + url, q);
          groups.push({
            title,
            key,
            list: res.methods || res.ips || res.networks,
          });
        }
        this.extra = { groups, peak: await api("pattern/peaks", q) };
        this.show("更多统计");
      } catch (e) {
        this.msg(e.message, true);
      }
    },
    async detect() {
      this.busy = true;
      try {
        let r = await api("anomaly/detect", this.query(), "POST");
        await this.load();
        this.msg(
          "命中 " +
            r.total +
            " 项，新增 " +
            r.inserted +
            " 条，已有 " +
            r.existing +
            " 条。" +
            (r.baseline === "ready" ? "" : "历史基线不足，仅展示规则命中。"),
        );
      } catch (e) {
        this.msg(e.message, true);
      } finally {
        this.busy = false;
      }
    },
    async resolve(r) {
      if (!confirm("标记这条告警为已解决？")) return;
      try {
        await api("anomaly/alerts/" + r.id + "/resolve", {}, "POST");
        await this.load();
      } catch (e) {
        this.msg(e.message, true);
      }
    },
    previous() {
      this.cursor = this.history.pop();
      this.load(true);
    },
    next() {
      this.history.push(this.cursor);
      this.cursor = this.data.next_cursor;
      this.load(true);
    },
  },
  async mounted() {
    icons();
    if (page !== "operations")
      try {
        await this.updateSources();
        if (window.diagnostics) this.restoreWindow();
      } catch (e) {
        this.msg(e.message, true);
        return;
      }
    this.load();
    if (+refresh)
      timer = setInterval(() => {
        if (
          (this.period === "live" || page === "operations") &&
          !this.loading &&
          !document.hidden
        )
          this.load();
      }, +refresh * 1000);
    window.addEventListener("resize", resize);
  },
  beforeUnmount() {
    clearInterval(timer);
    clearInterval(progress);
    window.removeEventListener("resize", resize);
    charts.forEach((c) => c.dispose());
    charts.clear();
  },
});
function resize() {
  charts.forEach((c) => c.resize());
}
app.mount("#app");
