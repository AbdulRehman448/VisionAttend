(function () {
  "use strict";

  const prefersReducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  /* -------------------------------------------------------------------------
     Navbar scroll shadow + mobile menu
     ------------------------------------------------------------------------- */
  const navbar = document.querySelector(".navbar");
  const navbarToggle = document.querySelector(".navbar-toggle");
  const navbarLinks = document.querySelector(".navbar-links");

  function syncNavbarScroll() {
    if (!navbar) return;
    navbar.classList.toggle("is-scrolled", window.scrollY > 8);
  }
  window.addEventListener("scroll", syncNavbarScroll, { passive: true });
  syncNavbarScroll();

  function setNavbarOpen(isOpen) {
    if (!navbarLinks || !navbarToggle) return;
    navbarLinks.classList.toggle("is-open", isOpen);
    navbarToggle.setAttribute("aria-expanded", String(isOpen));
    navbarToggle.setAttribute(
      "aria-label",
      isOpen ? "Close navigation menu" : "Open navigation menu"
    );
  }

  if (navbarToggle && navbarLinks) {
    navbarToggle.addEventListener("click", function () {
      setNavbarOpen(navbarToggle.getAttribute("aria-expanded") !== "true");
    });

    navbarLinks.addEventListener("click", function (event) {
      if (event.target.closest("a") && window.matchMedia("(max-width: 900px)").matches) {
        setNavbarOpen(false);
      }
    });

    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape" && navbarToggle.getAttribute("aria-expanded") === "true") {
        setNavbarOpen(false);
        navbarToggle.focus();
      }
    });

    window.addEventListener("resize", function () {
      if (window.innerWidth > 900 && navbarToggle.getAttribute("aria-expanded") === "true") {
        setNavbarOpen(false);
      }
    });
  }

  /* -------------------------------------------------------------------------
     Flash messages with hover-pause & dismiss
     ------------------------------------------------------------------------- */
  document.querySelectorAll(".flash-msg").forEach(function (message) {
    const dismissButton = message.querySelector(".flash-dismiss");
    let autoDismissTimer = null;
    let remainingMs = 6000;
    let startedAt = Date.now();

    function dismissMessage() {
      if (message.classList.contains("is-dismissing")) return;
      message.classList.add("is-dismissing");
      window.setTimeout(function () {
        message.remove();
      }, 320);
    }

    function startTimer() {
      startedAt = Date.now();
      autoDismissTimer = window.setTimeout(dismissMessage, remainingMs);
    }

    function pauseTimer() {
      if (autoDismissTimer) {
        window.clearTimeout(autoDismissTimer);
        autoDismissTimer = null;
        remainingMs = Math.max(800, remainingMs - (Date.now() - startedAt));
      }
    }

    startTimer();
    message.addEventListener("mouseenter", pauseTimer);
    message.addEventListener("mouseleave", startTimer);

    if (dismissButton) {
      dismissButton.addEventListener("click", function () {
        if (autoDismissTimer) window.clearTimeout(autoDismissTimer);
        dismissMessage();
      });
    }
  });

  /* -------------------------------------------------------------------------
     Password visibility toggle + Caps Lock indicator
     ------------------------------------------------------------------------- */
  document.querySelectorAll(".password-field").forEach(function (field) {
    const input = field.querySelector("input[type='password']");
    if (!input) return;

    const button = document.createElement("button");
    button.type = "button";
    button.className = "password-toggle";
    button.innerHTML = "<i class='fa-solid fa-eye'></i>";
    button.setAttribute("aria-label", "Show password");
    button.title = "Show password";

    button.addEventListener("click", function () {
      const revealed = input.type === "text";
      input.type = revealed ? "password" : "text";
      button.innerHTML = revealed
        ? "<i class='fa-solid fa-eye'></i>"
        : "<i class='fa-solid fa-eye-slash'></i>";
      const label = revealed ? "Show password" : "Hide password";
      button.setAttribute("aria-label", label);
      button.title = label;
      input.focus();
    });

    field.appendChild(button);

    // Optional caps-lock hint if a .caps-hint sibling exists
    const formGroup = field.closest(".form-group");
    const capsHint = formGroup ? formGroup.querySelector(".caps-hint") : null;
    if (capsHint) {
      const updateCaps = function (event) {
        if (typeof event.getModifierState === "function") {
          capsHint.hidden = !event.getModifierState("CapsLock");
        }
      };
      input.addEventListener("keydown", updateCaps);
      input.addEventListener("keyup", updateCaps);
      input.addEventListener("blur", function () {
        capsHint.hidden = true;
      });
    }
  });

  /* -------------------------------------------------------------------------
     Accessible Confirmation Modal (replaces native confirm())
     ------------------------------------------------------------------------- */
  const confirmModal = document.getElementById("ui-confirm-modal");
  const confirmTitle = document.getElementById("ui-confirm-title");
  const confirmMessage = document.getElementById("ui-confirm-message");
  const confirmAccept = document.getElementById("ui-confirm-accept");
  const confirmCancel = document.getElementById("ui-confirm-cancel");
  const confirmIcon = document.getElementById("ui-confirm-icon");
  let pendingConfirmForm = null;
  let lastFocusedElement = null;

  function closeConfirmModal() {
    if (!confirmModal || confirmModal.hidden) return;
    confirmModal.classList.remove("is-open");
    window.setTimeout(function () {
      confirmModal.hidden = true;
    }, prefersReducedMotion ? 0 : 180);
    pendingConfirmForm = null;
    if (lastFocusedElement && typeof lastFocusedElement.focus === "function") {
      lastFocusedElement.focus();
    }
  }

  function openConfirmModal(options) {
    if (!confirmModal) {
      return window.confirm(options.message);
    }
    lastFocusedElement = document.activeElement;
    confirmTitle.textContent = options.title || "Confirm Action";
    confirmMessage.textContent = options.message;
    confirmAccept.textContent = options.acceptLabel || "Confirm";
    confirmAccept.className =
      "btn btn-auto " + (options.variant === "danger" ? "btn-danger" : "btn-primary");

    if (confirmIcon) {
      confirmIcon.className =
        "ui-modal-icon " + (options.variant === "danger" ? "is-danger" : "is-warning");
      confirmIcon.innerHTML =
        options.variant === "danger"
          ? "<i class='fa-solid fa-triangle-exclamation'></i>"
          : "<i class='fa-solid fa-circle-question'></i>";
    }

    confirmModal.hidden = false;
    window.requestAnimationFrame(function () {
      confirmModal.classList.add("is-open");
      confirmAccept.focus();
    });
    return null;
  }

  if (confirmModal) {
    confirmCancel.addEventListener("click", closeConfirmModal);
    confirmModal.addEventListener("click", function (event) {
      if (event.target === confirmModal) {
        closeConfirmModal();
      }
    });
    document.addEventListener("keydown", function (event) {
      if (event.key === "Escape" && !confirmModal.hidden) {
        closeConfirmModal();
      }
    });
    confirmAccept.addEventListener("click", function () {
      const formToSubmit = pendingConfirmForm;
      pendingConfirmForm = null;
      confirmModal.classList.remove("is-open");
      confirmModal.hidden = true;
      if (formToSubmit) {
        formToSubmit.dataset.confirmed = "true";
        applySubmitLoading(formToSubmit);
        if (typeof formToSubmit.requestSubmit === "function") {
          formToSubmit.requestSubmit();
        } else {
          formToSubmit.submit();
        }
      }
    });
  }

  function applySubmitLoading(form) {
    const submitter = form.querySelector('button[type="submit"]:not([disabled]), input[type="submit"]:not([disabled])');
    if (!submitter || form.dataset.noLoading === "true") return;
    if (submitter.dataset.loadingApplied === "true") return;
    submitter.dataset.loadingApplied = "true";
    const loadingText = submitter.dataset.loadingText || "Processing...";
    submitter.classList.add("is-loading");
    submitter.setAttribute("aria-busy", "true");
    if (submitter.tagName === "BUTTON") {
      submitter.innerHTML = "<span class='btn-spinner' aria-hidden='true'></span> " + loadingText;
    }
    // Defer disabling slightly so submitter name/value are still posted
    window.setTimeout(function () {
      submitter.disabled = true;
    }, 10);
  }

  document.addEventListener("submit", function (event) {
    const form = event.target;
    if (!(form instanceof HTMLFormElement)) return;

    const confirmText = form.dataset.confirm;
    if (confirmText && form.dataset.confirmed !== "true") {
      event.preventDefault();
      pendingConfirmForm = form;
      openConfirmModal({
        title: form.dataset.confirmTitle || "Please Confirm",
        message: confirmText,
        acceptLabel: form.dataset.confirmLabel || "Confirm",
        variant: form.dataset.confirmVariant || "danger",
      });
      return;
    }

    // Dynamic pending-detections warning hook (for session review finalize)
    const dynamicConfirmFn = form.dataset.dynamicConfirm;
    if (dynamicConfirmFn && typeof window[dynamicConfirmFn] === "function" && form.dataset.confirmed !== "true") {
      const msg = window[dynamicConfirmFn](form);
      if (msg) {
        event.preventDefault();
        pendingConfirmForm = form;
        openConfirmModal({
          title: form.dataset.confirmTitle || "Finalize Session",
          message: msg,
          acceptLabel: form.dataset.confirmLabel || "Finalize Anyway",
          variant: form.dataset.confirmVariant || "primary",
        });
        return;
      }
    }

    if ((form.method || "get").toLowerCase() === "post") {
      applySubmitLoading(form);
    }
  });

  /* -------------------------------------------------------------------------
     Interactive Table Search, Filter Chips & Column Sorting
     ------------------------------------------------------------------------- */
  document.querySelectorAll("[data-table-toolbar]").forEach(function (toolbar) {
    const targetId = toolbar.dataset.tableTarget;
    const table = document.getElementById(targetId);
    if (!table || !table.tBodies.length) return;

    const tbody = table.tBodies[0];
    const searchInput = toolbar.querySelector("[data-table-search]");
    const clearBtn = toolbar.querySelector("[data-table-clear]");
    const countEl = toolbar.querySelector("[data-table-count]");
    const emptyEl = document.querySelector('[data-table-empty="' + targetId + '"]');
    const filterGroups = Array.from(toolbar.querySelectorAll("[data-filter-group]"));

    const activeFilters = {};
    filterGroups.forEach(function (group) {
      const key = group.dataset.filterGroup;
      activeFilters[key] = "all";
      group.addEventListener("click", function (event) {
        const chip = event.target.closest("[data-filter-value]");
        if (!chip) return;
        group.querySelectorAll("[data-filter-value]").forEach(function (btn) {
          btn.classList.remove("is-active");
          btn.setAttribute("aria-pressed", "false");
        });
        chip.classList.add("is-active");
        chip.setAttribute("aria-pressed", "true");
        activeFilters[key] = (chip.dataset.filterValue || "all").toLowerCase();
        applyFilters();
      });
    });

    function applyFilters() {
      const query = searchInput ? searchInput.value.trim().toLowerCase() : "";
      const rows = Array.from(tbody.rows);
      let visibleCount = 0;

      rows.forEach(function (row) {
        const text = (row.dataset.searchText || row.textContent || "").toLowerCase();
        let matches = !query || text.indexOf(query) !== -1;

        if (matches) {
          for (const key in activeFilters) {
            const want = activeFilters[key];
            if (want && want !== "all") {
              const attrName = "filter" + key.charAt(0).toUpperCase() + key.slice(1);
              const actual = (row.dataset[attrName] || "").toLowerCase();
              if (actual !== want) {
                matches = false;
                break;
              }
            }
          }
        }

        row.hidden = !matches;
        if (matches) visibleCount += 1;
      });

      if (clearBtn) {
        clearBtn.hidden = !query;
      }
      if (countEl) {
        countEl.textContent = "Showing " + visibleCount + " of " + rows.length;
      }
      if (emptyEl) {
        emptyEl.hidden = visibleCount > 0 || rows.length === 0;
      }

      // Emit custom event for pages that track visible/checked counts
      table.dispatchEvent(new CustomEvent("ui:tableFiltered", { detail: { visibleCount: visibleCount, totalCount: rows.length } }));
    }

    if (searchInput) {
      searchInput.addEventListener("input", applyFilters);
    }
    if (clearBtn && searchInput) {
      clearBtn.addEventListener("click", function () {
        searchInput.value = "";
        applyFilters();
        searchInput.focus();
      });
    }

    // Column sorting
    table.querySelectorAll("thead th[data-sort]").forEach(function (th, colIndex) {
      th.classList.add("is-sortable");
      th.setAttribute("tabindex", "0");
      th.setAttribute("role", "button");
      th.setAttribute("aria-sort", "none");

      const handleSort = function () {
        const sortType = th.dataset.sort || "text";
        const currentDir = th.dataset.sortDir === "asc" ? "desc" : "asc";

        table.querySelectorAll("thead th[data-sort]").forEach(function (other) {
          if (other !== th) {
            delete other.dataset.sortDir;
            other.setAttribute("aria-sort", "none");
          }
        });
        th.dataset.sortDir = currentDir;
        th.setAttribute("aria-sort", currentDir === "asc" ? "ascending" : "descending");

        const rows = Array.from(tbody.rows);
        const targetCellIndex = th.dataset.sortCol !== undefined ? parseInt(th.dataset.sortCol, 10) : th.cellIndex;

        rows.sort(function (a, b) {
          const cellA = a.cells[targetCellIndex];
          const cellB = b.cells[targetCellIndex];
          const rawA = cellA ? (cellA.dataset.sortValue !== undefined ? cellA.dataset.sortValue : cellA.textContent.trim()) : "";
          const rawB = cellB ? (cellB.dataset.sortValue !== undefined ? cellB.dataset.sortValue : cellB.textContent.trim()) : "";

          if (sortType === "number") {
            const numA = parseFloat(rawA);
            const numB = parseFloat(rawB);
            const validA = !Number.isNaN(numA);
            const validB = !Number.isNaN(numB);
            if (!validA && !validB) return 0;
            if (!validA) return 1;
            if (!validB) return -1;
            return currentDir === "asc" ? numA - numB : numB - numA;
          }

          return currentDir === "asc"
            ? rawA.localeCompare(rawB, undefined, { numeric: true, sensitivity: "base" })
            : rawB.localeCompare(rawA, undefined, { numeric: true, sensitivity: "base" });
        });

        rows.forEach(function (row) {
          tbody.appendChild(row);
        });
      };

      th.addEventListener("click", handleSort);
      th.addEventListener("keydown", function (event) {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          handleSort();
        }
      });
    });

    applyFilters();
  });

  /* -------------------------------------------------------------------------
     Collapsible Cards / Sections
     ------------------------------------------------------------------------- */
  document.querySelectorAll("[data-collapse-toggle]").forEach(function (btn) {
    const targetId = btn.dataset.collapseToggle;
    const panel = document.getElementById(targetId);
    if (!panel) return;

    btn.addEventListener("click", function () {
      const expanded = btn.getAttribute("aria-expanded") !== "false";
      btn.setAttribute("aria-expanded", String(!expanded));
      panel.hidden = expanded;
      btn.classList.toggle("is-collapsed", expanded);
    });
  });

  /* -------------------------------------------------------------------------
     Animated Count-Up for KPI tiles
     ------------------------------------------------------------------------- */
  if (!prefersReducedMotion) {
    document.querySelectorAll("[data-count-up]").forEach(function (el) {
      const raw = el.textContent.trim();
      const match = raw.match(/^(\d+(?:\.\d+)?)(.*)$/);
      if (!match) return;
      const target = parseFloat(match[1]);
      const suffix = match[2] || "";
      if (target === 0) return;

      const isDecimal = match[1].includes(".");
      const decimals = isDecimal ? (match[1].split(".")[1] || "").length : 0;
      const duration = 520;
      const start = performance.now();

      function tick(now) {
        const progress = Math.min(1, (now - start) / duration);
        const eased = 1 - Math.pow(1 - progress, 3);
        const current = target * eased;
        el.textContent = (isDecimal ? current.toFixed(decimals) : Math.round(current)) + suffix;
        if (progress < 1) {
          window.requestAnimationFrame(tick);
        } else {
          el.textContent = raw;
        }
      }
      window.requestAnimationFrame(tick);
    });
  }
})();
