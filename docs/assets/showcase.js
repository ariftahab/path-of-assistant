/* Video showcase (see showcase.css). Each node is a plain link to its mp4, so it also works without this file. */
(function () {
  var SVG = "http://www.w3.org/2000/svg";
  var HEIGHTS = [0, 15, 4, 18, 6, 16, 2, 13]; // px, the zigzag of a passive tree path

  document.querySelectorAll("[data-showcase]").forEach(function (root) {
    var video = root.querySelector("video");
    var play = root.querySelector(".showcase-play");
    var title = root.querySelector(".showcase-caption h2");
    var text = root.querySelector(".showcase-caption p");
    var path = root.querySelector(".showcase-path");
    var nodes = Array.prototype.slice.call(root.querySelectorAll(".showcase-nodes a"));
    var seen = nodes.map(function () { return 0; }); // where each video is, 0 to 1; a finished one stays 1
    var current = 0;

    function y(i) { return HEIGHTS[i % HEIGHTS.length]; }

    var svg = document.createElementNS(SVG, "svg");
    svg.setAttribute("class", "showcase-lines");
    svg.setAttribute("viewBox", "0 0 " + nodes.length * 100 + " 44");
    svg.setAttribute("preserveAspectRatio", "none");
    svg.setAttribute("aria-hidden", "true");
    function addLine(i, className) {
      var line = document.createElementNS(SVG, "line");
      line.setAttribute("class", className);
      line.setAttribute("x1", i * 100 + 50);
      line.setAttribute("y1", y(i) + 12);
      svg.appendChild(line);
      return line;
    }
    function setEnd(line, i, share) {
      line.setAttribute("x2", i * 100 + 50 + 100 * share);
      line.setAttribute("y2", y(i) + 12 + (y(i + 1) - y(i)) * share);
    }
    var fills = nodes.slice(1).map(function (_node, i) {
      setEnd(addLine(i, "track"), i, 1);
      return addLine(i, "fill");
    });
    path.insertBefore(svg, path.firstChild);

    // The line to the next node fills up while a video plays
    function draw() {
      nodes.forEach(function (node, i) {
        node.classList.toggle("seen", seen[i] >= 1);
        if (!fills[i]) return;
        fills[i].style.display = seen[i] > 0 ? "" : "none";
        setEnd(fills[i], i, seen[i]);
        nodes[i + 1].parentNode.style.setProperty("--fill", seen[i]);
      });
    }

    function start() {
      play.hidden = true;
      video.controls = true;
      var started = video.play();
      if (started) started.catch(function () { /* the browser wants a click: its own controls are there */ });
    }

    function show(i, andPlay) {
      current = i;
      var node = nodes[i];
      nodes.forEach(function (n) { n.removeAttribute("aria-current"); });
      node.setAttribute("aria-current", "true");
      title.textContent = node.getAttribute("data-title");
      text.textContent = node.getAttribute("data-text");
      play.setAttribute("aria-label", "Play video: " + node.getAttribute("data-title"));
      video.poster = node.getAttribute("data-poster");
      video.src = node.href;
      video.setAttribute("aria-label", node.getAttribute("data-title"));
      seen = seen.map(function (share) { return share >= 1 ? 1 : 0; }); // an unfinished video starts over
      draw();
      if (andPlay) start();
    }

    nodes.forEach(function (node, i) {
      node.style.setProperty("--y", y(i) + "px");
      node.addEventListener("click", function (e) {
        if (e.ctrlKey || e.metaKey || e.shiftKey) return;
        e.preventDefault();
        if (i === current) start();
        else show(i, true);
      });
    });

    play.addEventListener("click", function () { start(); video.focus(); });
    function follow() {
      if (!video.duration || seen[current] >= 1) return;
      seen[current] = Math.min(video.currentTime / video.duration, 0.999); // only "ended" finishes it
      draw();
    }
    video.addEventListener("timeupdate", follow);
    video.addEventListener("seeking", follow);
    video.addEventListener("ended", function () {
      seen[current] = 1;
      draw();
      if (nodes[current + 1]) show(current + 1, true);
    });

    // <a href="#workspace" data-show-video="overlay"> elsewhere on the page
    document.querySelectorAll("[data-show-video]").forEach(function (link) {
      link.addEventListener("click", function () {
        var i = nodes.findIndex(function (n) { return n.getAttribute("data-video") === link.getAttribute("data-show-video"); });
        if (i >= 0) show(i, true);
      });
    });

    video.volume = 0.5;
    video.controls = false;
    play.hidden = false;
    show(0, false);
  });
})();
