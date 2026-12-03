// Shared front-end helpers for the Smart Queue Management System.

document.addEventListener("DOMContentLoaded", () => {
  const toggle = document.getElementById("sidebarToggle");
  const sidebar = document.querySelector(".sidebar");
  if (toggle && sidebar) {
    toggle.addEventListener("click", () => sidebar.classList.toggle("open"));
  }

  // Auto-dismiss flash messages after a few seconds.
  document.querySelectorAll(".flash-stack .alert").forEach((el, i) => {
    setTimeout(() => {
      const alert = bootstrap.Alert.getOrCreateInstance(el);
      alert.close();
    }, 6000 + i * 400);
  });
});

const STATUS_COLORS = {
  WAITING: "#f59e0b",
  CALLED: "#2563eb",
  SERVING: "#0d9488",
  COMPLETED: "#16a34a",
  "NO-SHOW": "#dc2626",
};

const PALETTE = ["#2563eb", "#0d9488", "#f59e0b", "#7c3aed", "#dc2626", "#16a34a", "#0ea5e9", "#be185d"];

function makeLineChart(ctx, labels, values, label, color = "#2563eb") {
  return new Chart(ctx, {
    type: "line",
    data: {
      labels,
      datasets: [{
        label, data: values, borderColor: color,
        backgroundColor: color + "22", fill: true, tension: 0.35,
        pointRadius: 2, pointBackgroundColor: color,
      }],
    },
    options: baseOptions(),
  });
}

function makeBarChart(ctx, labels, values, label, colors = null) {
  return new Chart(ctx, {
    type: "bar",
    data: {
      labels,
      datasets: [{
        label, data: values,
        backgroundColor: colors || labels.map((_, i) => PALETTE[i % PALETTE.length]),
        borderRadius: 6, maxBarThickness: 42,
      }],
    },
    options: baseOptions(),
  });
}

function makeDoughnutChart(ctx, labels, values, colorMap = null) {
  const colors = colorMap ? labels.map(l => colorMap[l] || "#94a3b8") : labels.map((_, i) => PALETTE[i % PALETTE.length]);
  return new Chart(ctx, {
    type: "doughnut",
    data: { labels, datasets: [{ data: values, backgroundColor: colors, borderWidth: 2, borderColor: "#fff" }] },
    options: { plugins: { legend: { position: "bottom", labels: { boxWidth: 10, font: { size: 11 } } } }, cutout: "62%" },
  });
}

function baseOptions() {
  return {
    responsive: true,
    maintainAspectRatio: false,
    plugins: { legend: { display: false } },
    scales: {
      x: { grid: { display: false }, ticks: { font: { size: 10 } } },
      y: { beginAtZero: true, grid: { color: "#eef1f6" }, ticks: { font: { size: 10 }, precision: 0 } },
    },
  };
}

function emptyIfAllZero(canvas, values) {
  const allZero = values.every(v => !v);
  if (allZero) {
    const wrap = canvas.closest(".chart-card");
    const note = document.createElement("div");
    note.className = "empty-state";
    note.innerHTML = '<i class="bi bi-bar-chart"></i>No data for the selected range yet.';
    canvas.style.display = "none";
    wrap.appendChild(note);
    return true;
  }
  return false;
}
