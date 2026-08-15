/* Peshawar Police — front-end interactions */
(function () {
  "use strict";

  var services = [
    "Character Certificate",
    "Police Verification",
    "Tenant Registration (TIF)",
    "Guest / Hotel Registration",
    "Driving Licence Verification",
    "Fine / Challan Payment",
    "Online FIR",
    "Report Lost Documents",
    "Report an Incident",
    "Right to Public Services",
    "Complaint Against Police",
    "Vehicle Verification"
  ];

  var grid = document.getElementById("servicesGrid");
  if (grid) {
    services.forEach(function (name) {
      var a = document.createElement("a");
      a.href = "#complaint";
      a.className = "service-item";
      a.innerHTML = '<span class="dot"></span>' + name;
      grid.appendChild(a);
    });
  }

  /* Mobile nav toggle */
  var toggle = document.getElementById("navToggle");
  var nav = document.getElementById("mainNav");
  if (toggle && nav) {
    toggle.addEventListener("click", function () {
      var open = nav.classList.toggle("open");
      toggle.setAttribute("aria-expanded", open ? "true" : "false");
    });
    nav.addEventListener("click", function (e) {
      if (e.target.tagName === "A") {
        nav.classList.remove("open");
        toggle.setAttribute("aria-expanded", "false");
      }
    });
  }

  /* Animated stat counters */
  function animateCount(el) {
    var target = parseFloat(el.getAttribute("data-count")) || 0;
    var suffix = el.getAttribute("data-suffix") || "";
    var duration = 1400, t0 = null;
    function step(ts) {
      if (!t0) t0 = ts;
      var p = Math.min((ts - t0) / duration, 1);
      var eased = 1 - Math.pow(1 - p, 3);
      el.textContent = Math.floor(eased * target).toLocaleString() + suffix;
      if (p < 1) requestAnimationFrame(step);
      else el.textContent = target.toLocaleString() + suffix;
    }
    requestAnimationFrame(step);
  }

  var counters = document.querySelectorAll(".stat .num[data-count]");
  if ("IntersectionObserver" in window && counters.length) {
    var io = new IntersectionObserver(function (entries, obs) {
      entries.forEach(function (entry) {
        if (entry.isIntersecting) { animateCount(entry.target); obs.unobserve(entry.target); }
      });
    }, { threshold: 0.5 });
    counters.forEach(function (c) { io.observe(c); });
  } else {
    counters.forEach(animateCount);
  }

  /* Scroll-spy */
  var sections = Array.prototype.slice.call(document.querySelectorAll("section[id]"));
  var navLinks = Array.prototype.slice.call(document.querySelectorAll(".main-nav a"));
  function onScroll() {
    var pos = window.scrollY + 120, current = "home";
    sections.forEach(function (sec) { if (sec.offsetTop <= pos) current = sec.id; });
    navLinks.forEach(function (link) {
      link.classList.toggle("active", link.getAttribute("href") === "#" + current);
    });
  }
  window.addEventListener("scroll", onScroll, { passive: true });
  onScroll();
})();
