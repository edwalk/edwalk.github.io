(function () {
  "use strict";
  // Optional enhancement: copy buttons on code blocks. Only added when the
  // Clipboard API is available, so the site works fully without this file.
  if (!navigator.clipboard) return;

  document.querySelectorAll("pre > code").forEach(function (code) {
    var button = document.createElement("button");
    button.type = "button";
    button.className = "copy-btn";
    button.textContent = "copy";
    button.addEventListener("click", function () {
      navigator.clipboard.writeText(code.textContent).then(function () {
        button.textContent = "copied";
        setTimeout(function () { button.textContent = "copy"; }, 1500);
      }, function () { /* clipboard refused: leave the label alone */ });
    });
    code.parentElement.appendChild(button);
  });
})();
