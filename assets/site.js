/* All conversions stay in the browser. Only observed dates enter the chart. */
(function () {
  "use strict";
  const formats = new Map();
  const fmt = (value, digits) => {
    if (!formats.has(digits)) formats.set(digits, new Intl.NumberFormat("ko-KR", { maximumFractionDigits: digits, minimumFractionDigits: digits }));
    return formats.get(digits).format(value);
  };
  const decimal = (value) => fmt(value, 2);
  const won = (value) => (value >= 1000 ? fmt(Math.round(value), 0) : decimal(value));
  const plain = (value) => new Intl.NumberFormat("ko-KR", { maximumFractionDigits: 2 }).format(value);
  // 금액 칸: 쉼표를 빼고 읽어요. 숫자·쉼표·소수점 말고 다른 글자가 있으면 그대로 두어 오류로 알려요
  const parseAmount = (text) => (/^[\d,]*\.?\d*$/.test(text.trim()) && /\d/.test(text) ? Number(text.trim().replace(/,/g, "")) : Number(text.trim() === "" ? NaN : text));
  const groupDigits = (digits) => digits.replace(/^0+(?=\d)/, "").replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  // 1234567 → "123만 4,567". 조·억·만 단위로 읽어 줘요(소수는 뒤에 그대로)
  function koreanAmount(value) {
    const [whole, fraction] = String(value).split(".");
    let rest = BigInt(whole || "0");
    if (rest === 0n) return "0" + (fraction ? "." + fraction : "");
    const parts = [];
    for (const name of ["", "만", "억", "조"]) {
      const chunk = rest % 10000n;
      if (chunk) parts.unshift(groupDigits(String(chunk)) + name);
      rest /= 10000n;
      if (!rest) break;
    }
    const text = parts.join(" ");
    return fraction ? `${text}.${fraction}` : text;
  }
  const motion = typeof matchMedia === "function" ? matchMedia("(prefers-reduced-motion: reduce)") : { matches: false };
  const easing = "cubic-bezier(.22,1,.36,1)";
  const running = new Map();
  function animate(element, frames, duration, delay = 0) {
    if (!element || !element.animate || motion.matches) return;
    const previous = running.get(element);
    if (previous && typeof getComputedStyle === "function") {
      const current = getComputedStyle(element);
      frames[0] = { transform: current.transform, opacity: current.opacity };
    }
    if (previous) previous.cancel();
    let animation;
    try { animation = element.animate(frames, { duration, delay, easing }); }
    catch { return; }
    running.set(element, animation);
    animation.onfinish = () => running.delete(element);
  }
  function rollDigits(counter, before, text) {
    // Align at the decimal point even when rounding changes the displayed precision.
    const decimalIndex = (value) => value.match(/^[\d,]*/)[0].length;
    const shift = decimalIndex(before) - decimalIndex(text);
    counter.replaceChildren(...Array.from(text, (digit, index) => {
      const old = before[index + shift];
      if (!/\d/.test(digit) || digit === old) return digit;
      const slot = document.createElement("span");
      slot.className = "rolling-digit";
      const reel = document.createElement("span");
      reel.dataset.before = /\d/.test(old) ? old : "";
      reel.textContent = digit;
      slot.append(reel);
      return slot;
    }));
  }
  const converter = document.querySelector("[data-converter]");
  if (converter) {
    const amount = converter.querySelector("#amount");
    const currency = converter.querySelector("#currency");
    const swap = converter.querySelector("#direction");
    const label = converter.querySelector("#conversion-label");
    const output = converter.querySelector("output");
    const counter = converter.querySelector("[data-counter]");
    const swapLabel = converter.querySelector("[data-swap-label]") || swap;
    const icon = converter.querySelector(".swap-icon");
    const reading = converter.querySelector("#amount-reading");
    let turns = 0;
    let previousResult;
    function showResult(text, valid = true) {
      const before = previousResult;
      previousResult = valid ? text : null;
      output.textContent = text;
      if (!counter) return;
      counter.textContent = text;
      if (counter.replaceChildren && !motion.matches && before && before !== text && valid) {
        rollDigits(counter, before, text);
      }
      counter.hidden = false;
      output.classList.add("is-counted");
    }
    const option = () => currency.options[currency.selectedIndex];
    function convert() {
      const picked = option();
      const unit = picked.dataset.unit;
      const toKRW = swap.dataset.direction !== "from-krw";
      // 받침이 있으면 을, 없으면 를 (엔을, 달러를)
      const object = ((unit.charCodeAt(unit.length - 1) - 0xac00) % 28) ? "을" : "를";
      swapLabel.textContent = toKRW ? `원화를 ${unit}${picked.dataset.toward || "로"} 바꾸기` : `${unit}${object} 원화로 바꾸기`;
      const amountLabel = converter.querySelector('label[for="amount"]');
      if (amountLabel) amountLabel.textContent = toKRW ? `바꿀 금액(${unit})` : "바꿀 금액(원)";
      const input = parseAmount(amount.value);
      if (reading) {
        const ok = /^[\d,]*\.?\d*$/.test(amount.value.trim()) && Number.isFinite(input) && input >= 0 && input <= 1e12;
        reading.hidden = !ok;
        const plainText = amount.value.trim().replace(/,/g, "");
        reading.textContent = ok ? (toKRW ? `${koreanAmount(plainText)}${unit}` : `${koreanAmount(plainText)} 원`) : "";
      }
      if (amount.value.trim() === "" || !Number.isFinite(input) || input < 0 || input > 1e12) {
        label.textContent = "";
        showResult("0부터 1조까지 금액을 입력해 주세요.", false);
        amount.setAttribute("aria-invalid", "true");
        return;
      }
      amount.removeAttribute("aria-invalid");
      const rate = Number(picked.dataset.numerator) / Number(picked.dataset.denominator);
      if (toKRW) {
        label.textContent = `${plain(input)}${unit}${picked.dataset.topic} 약`;
        showResult(`${won(input * rate)}원`);
      } else {
        label.textContent = `${plain(input)}원은 약`;
        showResult(`${decimal(input / rate)}${unit}`);
      }
    }
    amount.disabled = false;
    currency.disabled = false;
    swap.hidden = false;
    // 치는 동안 쉼표를 넣고, 커서는 같은 숫자 뒤에 그대로 둬요
    function addCommas() {
      const raw = amount.value;
      if (!/^[\d,]*\.?\d*$/.test(raw)) return;
      const caret = typeof amount.selectionStart === "number" ? amount.selectionStart : raw.length;
      const digitsBefore = raw.slice(0, caret).replace(/,/g, "").length;
      const [whole, fraction] = raw.replace(/,/g, "").split(".");
      const formatted = groupDigits(whole) + (fraction !== undefined ? "." + fraction : "");
      if (formatted === raw) return;
      amount.value = formatted;
      if (typeof amount.setSelectionRange !== "function") return;
      let position = 0;
      for (let seen = 0; position < formatted.length && seen < digitsBefore; position += 1) if (formatted[position] !== ",") seen += 1;
      amount.setSelectionRange(position, position);
    }
    amount.addEventListener("input", () => { addCommas(); convert(); });
    currency.addEventListener("change", convert);
    swap.addEventListener("click", () => {
      swap.dataset.direction = swap.dataset.direction === "from-krw" ? "to-krw" : "from-krw";
      convert();
      if (icon) icon.style.transform = `rotate(${++turns * 180}deg)`;
      // The two values pass in opposite directions as their units change.
      animate(amount, [{ transform: "translateY(18px)" }, { transform: "translateY(0)" }], 260);
      animate(converter.querySelector(".result"), [{ transform: "translateY(-18px)" }, { transform: "translateY(0)" }], 260);
    });
    convert();
    motion.addEventListener?.("change", () => { if (counter) counter.textContent = output.textContent; });
    globalThis.addEventListener?.("pageshow", event => { if (event.persisted) convert(); });
  }

  const navigation = document.querySelector(".currencies");
  if (navigation) {
    const memory = globalThis.navigator?.deviceMemory;
    if (memory === undefined || memory > 3) navigation.classList.add("allow-glass");
    const links = Array.from(navigation.querySelectorAll("a"));
    const current = navigation.querySelector("[aria-current], [data-featured]");
    let selected;
    function syncCurrency() {
      const code = converter?.querySelector("#currency").value.toLowerCase();
      selected?.removeAttribute("data-selected");
      selected = current || links.find(link => link.getAttribute("href") === `/${code}/`) || (converter ? links[0] : null);
      selected?.setAttribute("data-selected", "");
      position(selected, lastTransform);
      document.querySelectorAll(".currency-row a").forEach(link => {
        link.closest("tbody").classList.toggle("chosen", link.getAttribute("href") === `/${code}/`);
      });
    }
    const indicator = document.createElement("span");
    indicator.className = "currency-indicator";
    indicator.setAttribute("aria-hidden", "true");
    indicator.hidden = true;
    navigation.append(indicator);
    navigation.classList.add("has-indicator");
    let lastTransform;
    function position(link, from) {
      if (!link) return;
      const bounds = link.getBoundingClientRect();
      const origin = navigation.getBoundingClientRect();
      const transform = `translateX(${bounds.left - origin.left}px) scaleX(${bounds.width})`;
      indicator.style.bottom = `${origin.bottom - bounds.bottom - 4}px`;
      indicator.style.transform = transform;
      indicator.hidden = false;
      if (from && from !== transform) animate(indicator, [{ transform: from }, { transform }], 300);
      lastTransform = transform;
    }
    let previous;
    try {
      previous = links.find((link) => link.getAttribute("href") === sessionStorage.getItem("fx-previous-currency"));
      sessionStorage.removeItem("fx-previous-currency");
    } catch (_) { /* Navigation still works when storage is unavailable. */ }
    if (previous) position(previous);
    const gap = document.querySelector(".gap-number");
    if (gap?.replaceChildren && !motion.matches) {
      const text = gap.textContent;
      const digits = document.createElement("span");
      digits.setAttribute("aria-hidden", "true");
      rollDigits(digits, previous?.dataset.gap || "", text);
      const spoken = document.createElement("span");
      spoken.className = "dx-sr";
      spoken.textContent = text;
      gap.replaceChildren(spoken, digits);
      motion.addEventListener?.("change", () => { gap.textContent = text; }, { once: true });
    }
    syncCurrency();
    converter?.querySelector("#currency").addEventListener("change", syncCurrency);
    globalThis.addEventListener?.("pageshow", syncCurrency);
    navigation.addEventListener("click", (event) => {
      const link = event.target.closest("a");
      if (!links.includes(link) || event.defaultPrevented || event.button > 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      try { sessionStorage.setItem("fx-previous-currency", selected ? selected.getAttribute("href") : link.getAttribute("href")); } catch (_) {}
      position(link, lastTransform);
      // Native links retain navigation, new-tab gestures and browser history.
    });
    if (typeof ResizeObserver === "function") new ResizeObserver(() => position(selected)).observe(navigation);
    if (document.fonts) document.fonts.ready.then(() => position(selected));
  }

  // Only pair a home row with its own currency page, including history traversal.
  let clearRatePair;
  function pairRate(event, other) {
    clearRatePair?.();
    const transition = event.viewTransition;
    if (!transition) return;
    const path = other?.url && !motion.matches ? new URL(other.url).pathname : "";
    const row = path && Array.from(document.querySelectorAll(".currency-row a")).find(link => link.pathname === path);
    const name = row || (path === "/" && document.querySelector(".currency-overview h1"));
    const rate = row ? row.closest("tr").querySelector("strong") : document.querySelector(".currency-overview .rate");
    function clear() {
      if (clearRatePair !== clear) return;
      name.style.viewTransitionName = rate.style.viewTransitionName = "";
      clearRatePair = undefined;
    }
    // Even an explicit skip can reject before the transition starts.
    transition.ready.catch(clear);
    transition.updateCallbackDone.catch(clear);
    transition.finished.then(clear, clear);
    if (!name || !rate) return transition.skipTransition();
    clearRatePair = clear;
    name.style.viewTransitionName = "currency-name";
    rate.style.viewTransitionName = "currency-rate";
  }
  globalThis.addEventListener?.("pageswap", event => pairRate(event, event.activation?.entry));
  globalThis.addEventListener?.("pagereveal", event => pairRate(event, globalThis.navigation?.activation?.from));

  const story = document.querySelector(".detail-grid .signal-position");
  if (story) {
    const mean = Number(story.dataset.average);
    const today = Number(story.dataset.today);
    const line = story.parentElement.style;
    line.setProperty("--start", Math.min(mean, today) + "%");
    line.setProperty("--distance", Math.abs(mean - today) + "%");
    line.setProperty("--origin", mean > today ? "right" : "left");
  }

  if (typeof IntersectionObserver === "function" && !motion.matches) {
    const observer = new IntersectionObserver((entries) => {
      entries.filter((entry) => entry.isIntersecting).forEach((entry, index) => {
        const element = entry.target;
        const delay = index * 50;
        observer.unobserve(element);
        element.style.animationDelay = `${delay}ms`;
        element.classList.add("reveal-enter");
        element.querySelectorAll(".signal-position").forEach((dot) => {
          animate(dot, [{ transform: `translateX(${dot.dataset.average}%)` }, { transform: `translateX(${dot.dataset.today}%)` }], 420, delay);
        });
      });
    }, { threshold: .15 });
    document.querySelectorAll(".currency-group, .archive-links > div").forEach((element) => {
      element.addEventListener("animationend", () => element.classList.remove("reveal-enter"), { once: true });
      // Keyboard focus must never land in content waiting for a reveal.
      element.addEventListener("focusin", () => {
        element.classList.remove("reveal-enter");
        observer.unobserve(element);
      });
      observer.observe(element);
    });
    motion.addEventListener?.("change", (event) => {
      if (!event.matches) return;
      observer.disconnect();
      document.querySelectorAll(".reveal-enter").forEach((element) => element.classList.remove("reveal-enter"));
    });
  }
  motion.addEventListener?.("change", (event) => {
    if (!event.matches) return;
    running.forEach((animation) => animation.cancel());
    running.clear();
    document.querySelector(".chart.draw")?.classList.remove("draw");
  });
  const initialChart = document.querySelector(".chart");
  let chartObserver;
  if (initialChart && typeof IntersectionObserver === "function" && !motion.matches) {
    chartObserver = new IntersectionObserver(entries => {
      if (!entries.some(entry => entry.isIntersecting)) return;
      chartObserver.disconnect();
      if (!motion.matches) initialChart.classList.add("draw");
    });
    chartObserver.observe(initialChart);
  }
  const data = document.getElementById("chart-data");
  if (!data) return;
  const points = JSON.parse(data.textContent);
  const chart = document.getElementById("trend-chart");
  const summary = document.getElementById("chart-summary");
  const controls = document.querySelector(".range-buttons");
  const day = (value) => Date.parse(`${value}T00:00:00Z`);
  const svgNS = "http://www.w3.org/2000/svg";
  function svgNode(tag, attrs) {
    const node = document.createElementNS(svgNS, tag);
    Object.entries(attrs).forEach(([key, value]) => node.setAttribute(key, String(value)));
    return node;
  }
  function scale(left, right) {
    const row = document.createElement("div");
    row.className = "chart-scale";
    for (const text of [left, right]) {
      const span = document.createElement("span");
      span.textContent = text;
      row.append(span);
    }
    return row;
  }
  function draw(days) {
    const cutoff = days ? day(points.at(-1)[0]) - (days - 1) * 86400000 : -Infinity;
    const selected = points.filter(([date]) => day(date) >= cutoff);
    const first = day(selected[0][0]);
    const last = day(selected.at(-1)[0]);
    const rates = selected.map((point) => point[1]);
    const low = Math.min(...rates);
    const high = Math.max(...rates);
    const spread = high - low || Math.max(high * 0.01, 0.01);
    const svg = svgNode("svg", { class: "chart", viewBox: "0 0 900 240", preserveAspectRatio: "none", role: "img", "aria-label": "선택한 기간의 원화 환율" });
    const title = svgNode("title", {});
    title.textContent = `${selected[0][0]}~${selected.at(-1)[0]} · ${selected.length}개 관측`;
    svg.append(title, svgNode("path", { class: "grid", d: "M20 30H880M20 120H880M20 210H880" }));
    const group = svgNode("g", { class: "observations" });
    let previous;
    for (const [date, rate] of selected) {
      const x = 20 + ((day(date) - first) / Math.max(last - first, 86400000)) * 860;
      const y = 210 - ((rate - low) / spread) * 180;
      if (previous && day(date) - day(previous.date) === 86400000) {
        group.append(svgNode("line", { x1: previous.x, y1: previous.y, x2: x, y2: y }));
      }
      const dot = svgNode("circle", { cx: x, cy: y, r: 3 });
      const label = svgNode("title", {});
      label.textContent = `${date}: ${decimal(rate)}원`;
      dot.append(label);
      group.append(dot);
      previous = { x, y, date };
    }
    svg.append(group);
    chart.replaceChildren(scale(`최고 ${decimal(high)}원`, `최저 ${decimal(low)}원`), svg, scale(selected[0][0], selected.at(-1)[0]));
    summary.textContent = `${selected.length}개 관측 · 점은 실제 관측이에요. 빈 날짜는 선으로 잇지 않아요.`;
    controls.querySelectorAll("button").forEach((button) => button.setAttribute("aria-pressed", String(Number(button.dataset.range) === days)));
    chartObserver?.disconnect();
    if (!motion.matches) svg.classList.add("draw");
  }
  controls.hidden = false;
  controls.addEventListener("click", (event) => {
    const button = event.target.closest("button[data-range]");
    if (button && button.getAttribute("aria-pressed") !== "true") draw(Number(button.dataset.range));
  });
})();
