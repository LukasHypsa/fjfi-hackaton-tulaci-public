/** Small HTML building blocks shared by several views. */

import { Icons } from "./icons.js";
import { escapeHtml } from "./state.js";

const LEFT_TOGGLE_SELECTOR = "[data-toggle-left-sidebar]";

function leftToggleLook(isOpen) {
  return {
    icon: isOpen ? Icons.panelLeftClose : Icons.panelLeftOpen,
    label: isOpen ? "Hide sidebar" : "Show sidebar",
  };
}

/**
 * Markup for the icon button that shows or hides the left case sidebar.
 * @param {boolean} isOpen Whether the sidebar is currently shown.
 * @returns {string}
 */
export function renderLeftSidebarToggle(isOpen) {
  const { icon, label } = leftToggleLook(isOpen);
  return `<button type="button" class="btn btn-icon" data-toggle-left-sidebar title="${label}" aria-label="${label}" aria-pressed="${isOpen}">${icon}</button>`;
}

/**
 * Wire the sidebar toggle rendered inside *container* to `actions.toggleLeftSidebar`.
 * @param {ParentNode} container
 * @param {{ toggleLeftSidebar: () => void }} actions
 */
export function bindLeftSidebarToggle(container, actions) {
  container.querySelector(LEFT_TOGGLE_SELECTOR)?.addEventListener("click", () => {
    actions.toggleLeftSidebar();
  });
}

/**
 * Update every sidebar toggle on the page in place (no re-render needed).
 * @param {boolean} isOpen Whether the sidebar is now shown.
 */
export function syncLeftSidebarToggles(isOpen) {
  const { icon, label } = leftToggleLook(isOpen);
  document.querySelectorAll(LEFT_TOGGLE_SELECTOR).forEach((btn) => {
    btn.innerHTML = icon;
    btn.title = label;
    btn.setAttribute("aria-label", label);
    btn.setAttribute("aria-pressed", String(isOpen));
  });
}

/**
 * Colored verdict badge (square marker plus label) with the threshold explanation
 * as its tooltip. Returns *fallback* when there is no verdict yet.
 * @param {{ label: string, level: string, explanation?: string } | null | undefined} verdict
 * @param {string} [fallback]
 * @returns {string}
 */
export function renderVerdictBadge(verdict, fallback = "") {
  if (!verdict) return fallback;
  const level = escapeHtml(verdict.level);
  return `<span class="verdict level-${level}" title="${escapeHtml(verdict.explanation || "")}">
      <span class="verdict-sq sq-${level}"></span>
      ${escapeHtml(verdict.label)}
    </span>`;
}
