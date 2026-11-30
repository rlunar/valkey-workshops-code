/* Harvest client: draws what the server sends over the WebSocket and sends the steering direction.
 * The server is authoritative; this page only renders the view and the board. */
(function () {
  "use strict";
  const COLORS = { human: 0xffd36e, greedy: 0x6983ff, wanderer: 0xe87ea1, farmer: 0x4fd1c5 };
  const RESOURCE = { f: 0x7bd88f, w: 0xc89b6d, s: 0xcbd5e0 };
  const WORLD = 4000;
  let state = null, socket = null, myName = "you", steer = { dx: 0, dy: 0 }, sent = "";

  function connect(name) {
    // Relative to the page, so it works at /proxy/8086/ behind code-server as well as on localhost.
    const base = location.pathname.replace(/[^/]*$/, "");
    const url = (location.protocol === "https:" ? "wss://" : "ws://") + location.host + base + "ws?name=" + encodeURIComponent(name);
    socket = new WebSocket(url);
    socket.onmessage = (event) => {
      state = JSON.parse(event.data);
      if (state.board) renderBoard(state);
    };
    socket.onclose = () => { document.getElementById("me").textContent = "Disconnected. Reload the page to play again."; };
  }

  function li(text, mine) {
    const item = document.createElement("li");
    item.textContent = text;
    if (mine) item.className = "me";
    return item;
  }

  function renderBoard(s) {
    const me = "human:" + myName;
    document.getElementById("me").textContent = `Population ${s.me[3].toLocaleString()} · rank ${s.rank ? s.rank.toLocaleString() : "…"}`;
    const around = document.getElementById("around");
    around.replaceChildren(...(s.around || []).map(([rank, id, pop]) => {
      const item = li(`${label(id)} · ${pop.toLocaleString()}`, id === me);
      item.value = rank;
      return item;
    }));
    const top = document.getElementById("top");
    top.replaceChildren(...((s.board && s.board.top) || []).map(([id, pop]) => li(`${label(id)} · ${pop.toLocaleString()}`, id === me)));
    if (s.board && s.board.on_board) {
      document.getElementById("stats").textContent =
        `${s.board.on_board.toLocaleString()} on the board · ${s.board.unique_today.toLocaleString()} unique players today · ` +
        `tick ${s.board.tick_ms} ms · Valkey ${s.board.push_ms} ms`;
    }
  }

  function label(id) { return id.startsWith("human:") ? id.slice(6) : id.replace("bot:", "Bot "); }

  class Arena extends Phaser.Scene {
    create() {
      this.g = this.add.graphics();
      this.keys = this.input.keyboard.createCursorKeys();
      this.names = [];
    }

    update() {
      // Steering: the arrow keys, or the mouse relative to the centre of the screen.
      const k = this.keys, p = this.input.activePointer;
      let dx = (k.right.isDown ? 1 : 0) - (k.left.isDown ? 1 : 0), dy = (k.down.isDown ? 1 : 0) - (k.up.isDown ? 1 : 0);
      if (!dx && !dy && p.isDown === false && p.x > 0) {
        dx = p.x - this.scale.width / 2; dy = p.y - this.scale.height / 2;
        if (Math.hypot(dx, dy) < 30) { dx = 0; dy = 0; }
      }
      steer = { dx: Math.round(dx * 100) / 100, dy: Math.round(dy * 100) / 100 };
      const message = JSON.stringify(steer);
      if (socket && socket.readyState === 1 && message !== sent) { socket.send(message); sent = message; }
      if (state) this.draw();
    }

    draw() {
      const g = this.g, w = this.scale.width, h = this.scale.height, [mx, my] = state.me;
      const ox = w / 2 - mx, oy = h / 2 - my;
      g.clear();
      g.fillStyle(0x1a2026).fillRect(0, 0, w, h);
      g.lineStyle(1, 0x2d3748, 1);
      for (let x = Math.ceil(-ox / 200) * 200; x < -ox + w; x += 200) g.lineBetween(x + ox, 0, x + ox, h);
      for (let y = Math.ceil(-oy / 200) * 200; y < -oy + h; y += 200) g.lineBetween(0, y + oy, w, y + oy);
      g.lineStyle(3, 0x30176e, 1).strokeRect(ox, oy, WORLD, WORLD);
      for (const [kind, x, y] of state.resources) {
        g.fillStyle(RESOURCE[kind]);
        if (kind === "f") g.fillCircle(x + ox, y + oy, 4);
        else if (kind === "w") g.fillTriangle(x + ox, y + oy - 6, x + ox - 5, y + oy + 4, x + ox + 5, y + oy + 4);
        else g.fillRect(x + ox - 4, y + oy - 4, 8, 8);
      }
      this.names.forEach((t) => t.destroy());
      this.names = [];
      for (const [id, name, strategy, x, y, r] of state.settlements) {
        const mine = id === "human:" + myName;
        g.fillStyle(COLORS[strategy], mine ? 1 : 0.85).fillCircle(x + ox, y + oy, r);
        if (mine) g.lineStyle(3, 0xffffff, 1).strokeCircle(x + ox, y + oy, r + 2);
        if (mine || r > 24) {
          this.names.push(this.add.text(x + ox, y + oy, mine ? name : name.replace("Bot ", ""),
            { fontFamily: "Open Sans, sans-serif", fontSize: "12px", color: "#1a2026" }).setOrigin(0.5));
        }
      }
    }
  }

  document.querySelector("#join form").addEventListener("submit", (event) => {
    event.preventDefault();
    myName = document.getElementById("name").value;
    document.getElementById("join").remove();
    connect(myName);
    new Phaser.Game({
      type: Phaser.AUTO, parent: "game", backgroundColor: "#1a2026", scene: Arena,
      scale: { mode: Phaser.Scale.RESIZE, width: "100%", height: "100%" },
    });
  });
})();
