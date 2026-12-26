// Loaded only when the optional workbench is enabled.
const runningStates = ["created", "running", "paused", "cancelling", "saving"];
const alertSkills = {
  server: "diagnose-5xx",
  endpoint: "diagnose-5xx",
  slow: "diagnose-slow-request",
  frequency: "analyze-traffic-spike",
};
const skillNames = {
  "diagnose-5xx": "5xx 故障排查",
  "diagnose-slow-request": "慢请求诊断",
  "analyze-traffic-spike": "请求量突增分析",
};
const modes = {
  rules: "本地技能 · 不调用模型",
  local: "本地模型",
  cloud: "云端模型",
};
const statuses = {
  created: "等待执行",
  running: "执行中",
  paused: "已暂停",
  cancelling: "取消中",
  saving: "保存中",
  completed: "已完成",
  limited: "结果不完整",
  cancelled: "已取消",
  failed: "失败",
  pending: "根因待确认",
  confirmed: "已人工确认",
  revoked: "已撤销",
  invalidated: "证据失效",
  localized: "已定位异常",
  no_signal: "未达到判据",
  inconclusive: "信息不足",
  available: "可回查",
  changed: "内容变化",
  missing: "已缺失",
  invalid: "无效",
  expired: "已过期",
  model_unavailable: "模型不可用",
  temporary: "服务暂时不可用",
  timeout: "单次调用超时",
  time_budget: "总时间已用尽",
  tool_budget: "工具额度已用尽",
  token_budget: "Token 额度已用尽",
  cost_budget: "费用额度已用尽",
  round_budget: "模型轮数已用尽",
  insufficient_baseline: "基线不足",
  current_sparse: "当前请求少于 20 条",
  baseline_sparse: "前窗请求少于 20 条",
  current_minute_gaps: "当前窗口存在空分钟",
  baseline_minute_gaps: "前窗存在空分钟",
  baseline_empty: "前窗无请求",
  current_empty: "当前窗口无请求",
  empty_window: "空窗口",
  alert_not_correlated: "未能关联告警与样本",
  alert_unavailable: "当前来源或窗口未找到告警",
  no_path_control: "缺少同路径对照",
  other_paths_sparse: "其他路径样本有限",
  partial_results: "部分工具仅返回摘要或分页结果",
  no_results: "无匹配数据",
  data_changed: "查询期间数据发生变化",
  sample_truncated: "仅展示部分请求",
  current_latency_incomplete: "当前耗时数据不足",
  baseline_latency_incomplete: "前窗耗时数据不足",
  no_latency: "缺少耗时记录",
  no_traffic_sample: "没有匹配的流量样本",
  query_failed: "工具查询失败",
  unverified_claim: "模型引用未通过核验",
  insufficient_evidence: "缺少可核验事实",
  repeated_query: "已阻止重复查询",
  internal_error: "诊断异常",
  note: "补充处理记录",
  confirm: "确认根因",
  correct: "更正根因",
  revoke: "撤销确认",
};
function windowLink(pageName, scope, extra = {}) {
  const q = new URLSearchParams({
    ...extra,
    granularity: scope.granularity,
    start_time: scope.start_time,
    end_time: scope.end_time,
  });
  if (scope.source_id) q.set("source_id", scope.source_id);
  return "/" + pageName + "?" + q;
}
let poll,
  revision = 0;
window.diagnostics = {
  data: () => ({
    alertSkills,
    skillNames,
    modes,
    alertId: null,
    aggregateAlert: null,
    skill: "",
    question: "",
    mode: "rules",
    job: null,
    recent: [],
    active: [],
    sample: null,
    review: { operation: "note" },
    metricLabels: {
      total_requests: "请求数",
      server_errors: "5xx 次数",
      rate_5xx: "5xx 占比 (%)",
      p95: "P95 (ms)",
      qps: "QPS",
      minutes_without_requests: "空分钟",
    },
  }),
  computed: {
    errorPeak() {
      return this.data?.error_rate?.trend.reduce(
        (a, b) => (b.server_errors > (a?.server_errors || 0) ? b : a),
        null,
      );
    },
    running() {
      return runningStates.includes(this.job?.state);
    },
    comparison() {
      return this.job?.observed?.comparison;
    },
    trafficPeak() {
      return this.job?.observed?.contributors?.bucket[0];
    },
    chartLink() {
      const traffic = this.job.focus === "traffic";
      return (
        windowLink(traffic ? "" : "performance", this.job.scope) +
        (traffic
          ? "#trend"
          : this.job.focus === "latency"
            ? "#latency"
            : "#errors")
      );
    },
    windowScope() {
      return {
        source_id: this.source,
        start_time: this.range.start,
        end_time: this.range.end,
        granularity: this.period === "live" ? "minute" : this.grain,
      };
    },
    baselineStart() {
      return new Date(
        2 * Date.parse(this.range.start) - Date.parse(this.range.end),
      ).toISOString();
    },
    formChanged() {
      if (this.period !== "custom") return false;
      return (
        Date.parse(this.start + "Z") !== Date.parse(this.range.start) ||
        Date.parse(this.end + "Z") !== Date.parse(this.range.end)
      );
    },
  },
  methods: {
    windowLink,
    label(k) {
      return statuses[k] || k;
    },
    money(v) {
      return "$" + (v / 1000000).toFixed(6);
    },
    requestFor(ref) {
      const step = this.job.trace.find((t) => t.ref === ref);
      return this.job.evidence.find(
        (r) => r.request === step?.arguments?.evidence_ref,
      );
    },
    symptom(text) {
      const peak = this.job.observed.http?.peak_errors?.time;
      return peak && text.startsWith(peak)
        ? this.windowTime(peak) + " " + this.zone + text.slice(peak.length)
        : text;
    },
    windowTime(t) {
      const ms = new Date(t).getUTCMilliseconds();
      return this.stamp(t) + (ms ? "." + String(ms).padStart(3, "0") : "");
    },
    diagnoseLink(skill, peak, alertId) {
      const scope = { ...this.windowScope };
      if (peak) {
        const t = Date.parse(peak.time),
          length = { minute: 60000, hour: 3600000, day: 86400000 }[this.grain];
        scope.start_time = new Date(
          Math.max(t, Date.parse(this.range.start)),
        ).toISOString();
        scope.end_time = new Date(
          Math.min(t + length, Date.parse(this.range.end)),
        ).toISOString();
      }
      const extra = { skill };
      if (alertId) extra[this.source ? "alert" : "aggregate"] = alertId;
      return windowLink("diagnostics", scope, extra);
    },
    restoreWindow() {
      const q = new URLSearchParams(location.search);
      if (page === "diagnostics") {
        if (!this.source && this.sources.length === 1)
          this.source = this.sources[0].id;
        if (Object.hasOwn(skillNames, q.get("skill")))
          this.skill = q.get("skill");
        this.aggregateAlert = Number(q.get("aggregate")) || null;
      }
      if (!q.has("start_time") || !q.has("end_time")) return;
      if (q.has("source_id")) {
        const source = Number(q.get("source_id"));
        if (!this.sources.some((s) => s.id === source))
          throw Error("原日志来源不可用，请重新选择");
        this.source = source;
        this.alertId = Number(q.get("alert")) || null;
      } else if (this.sources.length !== 1) this.source = "";
      this.period = "custom";
      this.start = new Date(q.get("start_time")).toISOString().slice(0, -1);
      this.end = new Date(q.get("end_time")).toISOString().slice(0, -1);
      if (Object.hasOwn(this.units, q.get("granularity")))
        this.grain = q.get("granularity");
    },
    resetBoard() {
      clearTimeout(poll);
      revision++;
      this.job = null;
      this.active = [];
      this.recent = [];
      this.sample = null;
      this.data = null;
    },
    async loadBoard(q, id) {
      const [config, stats, list] = await Promise.all([
        api("diagnostics/config"),
        api("stats/traffic", q),
        this.source
          ? api("diagnostics/tasks", { source_id: this.source })
          : null,
      ]);
      if (id !== seq) return;
      this.mode = "rules";
      if (list) {
        this.recent = list.recent;
        this.active = list.active;
        if (list.active.length) this.openJob(list.active[0].task_id);
      }
      return { ...config, time_range: stats.time_range };
    },
    async startJob() {
      if (this.busy || this.running || this.formChanged || !this.source) return;
      const intent = this.alertId
        ? { alert_id: this.alertId }
        : this.skill
          ? { skill: this.skill }
          : { question: this.question.trim() };
      if (
        this.mode === "cloud" &&
        !confirm("将脱敏统计事实发送至已配置的云端模型并按用量计费。继续诊断？")
      )
        return;
      const id = seq;
      this.busy = true;
      this.note = "";
      try {
        const result = await api("diagnostics/tasks", {}, "POST", {
          ...this.windowScope,
          ...intent,
          mode: this.mode,
        });
        if (id === seq) {
          this.mode = "rules";
          await this.openJob(result.task_id);
        }
      } catch (e) {
        this.msg(e.message, true);
      } finally {
        this.busy = false;
      }
    },
    async openJob(taskId) {
      clearTimeout(poll);
      this.sample = null;
      this.job = null;
      this.review = { operation: "note" };
      const current = ++revision,
        source_id = this.source;
      const update = async () => {
        try {
          const job = await api("diagnostics/tasks/" + taskId, { source_id });
          if (revision !== current) return;
          this.job = job;
          if (this.running) {
            poll = setTimeout(update, 450);
            return;
          }
          const list = await api("diagnostics/tasks", { source_id });
          if (revision === current) {
            this.recent = list.recent;
            this.active = list.active;
          }
        } catch (e) {
          if (revision === current)
            this.msg(e.message + "，请刷新后重试", true);
        }
      };
      await update();
    },
    async changeJob(operation) {
      const current = revision,
        taskId = this.job.task_id;
      this.busy = true;
      this.note = "";
      try {
        const update = operation === "review";
        const path = update ? "review" : "control/" + operation;
        const body = update
          ? { ...this.review, version: this.job.version }
          : {};
        if (!["confirm", "correct"].includes(body.operation)) {
          delete body.cause;
          delete body.candidate;
        }
        if (!body.candidate) delete body.candidate;
        await api(
          "diagnostics/tasks/" + taskId + "/" + path,
          { source_id: this.source },
          "POST",
          body,
        );
        if (current === revision) await this.openJob(taskId);
      } catch (e) {
        this.msg(e.message, true);
      } finally {
        this.busy = false;
      }
    },
    async lookup(row) {
      const current = revision;
      try {
        const sample = await api(
          "diagnostics/tasks/" +
            this.job.task_id +
            "/evidence/" +
            row.evidence_id,
          { source_id: this.source },
        );
        if (current !== revision) return;
        if (sample.status !== "available") {
          this.msg(
            "证据" + this.label(sample.status) + "，已重新核验报告",
            true,
          );
          return this.openJob(this.job.task_id);
        }
        this.sample = sample;
        this.$refs.dialog.showModal();
      } catch (e) {
        this.msg(e.message, true);
      }
    },
    traceText(t) {
      if (t.error) return this.label(t.error);
      if (t.kind === "model") return t.action || "模型分析中";
      if (!t.summary) return "查询中";
      const facts = t.summary.facts;
      const lead = facts
        .filter((f) => f.window === "current")
        .slice(0, 3)
        .map(
          (f) =>
            (this.metricLabels[f.metric] || f.metric) +
            " " +
            Number(f.value.toFixed(3)),
        );
      return lead.join(" · ") || this.label(t.summary.reason) || "无指标";
    },
  },
  beforeUnmount() {
    clearTimeout(poll);
    revision++;
  },
};
