/* Endemicity · share pages: forward to the section the link names, keeping its ?query (a state, a virus). */
"use strict";
(function () {
  const to = document.documentElement.dataset.to || "/";
  const hash = to.indexOf("#") >= 0 ? to.slice(to.indexOf("#")) : "";
  window.location.replace(to.split("#")[0] + window.location.search + (window.location.hash || hash));
})();
