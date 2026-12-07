/* Magia☆Record 存档编辑器 —— 前端（原生 JS，无构建） */
(function () {
  'use strict';

  var S = { status: null, tab: 'overview', page: {}, busy: false, piecePicker: null, charaSel: null, charaPanel: null,
    spiritSel: null, pieceSel: null, deckSel: null, chapterMap: null, sectionSel: null,
    questTab: 'normal',
    branchPoint: null,
    evTab: null,
    branchPart: null,
    pieceFilter: { rank: '', type: '', limit: '', charaId: '', sort: '', order: 'desc', keyword: '' },
    itemsNav: { family: null, group: null }, open: {} };

  var TABS = [
    { id: 'overview', label: '概览' },
    { id: 'resources', label: '资源与状态' },
    { id: 'items', label: '道具' },
    { id: 'charas', label: '魔法少女' },
    { id: 'pieces', label: '记忆结晶' },
    { id: 'decks', label: '队伍' },
    { id: 'events', label: '活动' },
    { id: 'chapters', label: '剧情关卡' },
    { id: 'challenges', label: '挑战' },
    { id: 'gifts', label: '养成素材（gift）' },
    { id: 'raw', label: '原始 JSON' }
  ];

  function $(id) { return document.getElementById(id); }
  function esc(text) {
    return String(text === null || text === undefined ? '' : text)
      .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
  }
  // 游戏文本用「＠」做换行，前端统一转成 \n（配合 white-space: pre-wrap）
  function nl(text) {
    return String(text === null || text === undefined ? '' : text).replace(/[＠@]/g, '\n');
  }

  function fmt(value) {
    if (value === null || value === undefined) { return '—'; }
    if (typeof value === 'number') { return value.toLocaleString('zh-CN'); }
    return esc(value);
  }
  function thumb(url, label, cls) {
    if (!url) { return ''; }
    return '<img class="' + (cls || 'thumb') + '" loading="lazy" src="' + esc(url) + '" alt="' + esc(label || '') + '"'
      + ' onerror="this.classList.add(\'missing\');this.removeAttribute(\'src\')">';
  }

  function api(path, body) {
    var options = { headers: { 'Content-Type': 'application/json' } };
    if (body !== undefined) { options.method = 'POST'; options.body = JSON.stringify(body); }
    return fetch(path, options).then(function (response) {
      return response.json().catch(function () {
        throw new Error('服务返回非 JSON（HTTP ' + response.status + '）');
      }).then(function (payload) {
        if (payload && payload.ok === false) { throw new Error(payload.error || ('请求失败: ' + path)); }
        return payload;
      });
    });
  }

  var toastTimer = null;
  function toast(message, kind) {
    var node = $('toast');
    node.textContent = message;
    node.className = 'toast show ' + (kind || '');
    if (toastTimer) { clearTimeout(toastTimer); }
    toastTimer = setTimeout(function () { node.className = 'toast'; }, kind === 'err' ? 8000 : 3000);
  }
  function fail(error) { toast(error && error.message ? error.message : String(error), 'err'); }

  function pageOf(tabId) {
    if (!S.page[tabId]) { S.page[tabId] = { offset: 0, q: '', only: '' }; }
    return S.page[tabId];
  }

  // ------------------------------------------------------------ 顶部

  function renderMeta() {
    var status = S.status;
    var meta = $('archiveMeta');
    var badge = $('dirtyBadge');
    if (!status || !status.loaded) {
      meta.textContent = '未打开存档';
      badge.className = 'badge off';
      badge.textContent = '无改动';
      return;
    }
    var summary = status.summary;
    meta.textContent = [summary.label, '模板 ' + summary.template, 'revision ' + summary.revision,
      'bank ' + summary.bank, summary.parts + ' 片 / ' + summary.bytes.toLocaleString('zh-CN') + ' 字节',
      summary.encoding ? '编码 ' + summary.encoding : '存储 raw', summary.path].join(' · ');
    if (status.dirty) {
      badge.className = 'badge dirty';
      badge.textContent = '未保存改动（撤销栈 ' + status.undoDepth + '）';
    } else {
      badge.className = 'badge on';
      badge.textContent = '未改动';
    }
  }

  function refreshStatus() {
    return api('/api/status').then(function (payload) { S.status = payload; renderMeta(); return payload; });
  }

  function renderTabs() {
    var nav = $('tabs');
    nav.innerHTML = '';
    TABS.forEach(function (tab) {
      var button = document.createElement('button');
      button.textContent = tab.label;
      button.className = S.tab === tab.id ? 'active' : '';
      button.addEventListener('click', function () {
        if (S.tab === tab.id) { return; }
        S.tab = tab.id;
        S.charaSel = null;
        S.charaPanel = null;
        S.pieceSel = null;
        S.deckSel = null;
        S.chapterMap = null;
        S.sectionSel = null;
        S.spiritSel = null;
        renderTabs();
        render();
      });
      nav.appendChild(button);
    });
  }

  // ------------------------------------------------------------ 地址路由（浏览器前进 / 后退）

  var suppressHash = false;

  function stateHash() {
    var parts = [S.tab];
    if (S.tab === 'charas' && S.charaSel) {
      parts.push(encodeURIComponent(S.charaSel));
      if (S.charaPanel) { parts.push(S.charaPanel); }
    } else if (S.tab === 'pieces' && S.pieceSel) {
      parts.push(encodeURIComponent(S.pieceSel));
    } else if (S.tab === 'decks' && S.deckSel) {
      parts.push(encodeURIComponent(S.deckSel));
    } else if (S.tab === 'chapters' && S.chapterMap) {
      parts.push(encodeURIComponent(S.chapterMap));
      if (S.sectionSel) { parts.push(encodeURIComponent(S.sectionSel)); }
    } else if (S.tab === 'events' && S.eventSel) {
      parts.push(encodeURIComponent(S.eventSel));
    } else if (S.tab === 'items') {
      var nav = S.itemsNav || {};
      if (nav.itemMode === 'timeline') {
        parts.push('timeline');
        if (nav.timelineKey) { parts.push(encodeURIComponent(nav.timelineKey)); }
      } else if (nav.family) {
        parts.push('family', encodeURIComponent(nav.family));
        if (nav.group) { parts.push(encodeURIComponent(nav.group)); }
      }
    }
    return '#/' + parts.join('/');
  }

  function syncHash() {
    var target = stateHash();
    if (window.location.hash === target) { return; }
    suppressHash = true;
    window.location.hash = target;
  }

  function applyHash() {
    var raw = String(window.location.hash || '').replace(/^#\/?/, '');
    var parts = raw.split('/').filter(function (item) { return item; });
    var tab = parts[0] || 'overview';
    var known = TABS.filter(function (item) { return item.id === tab; });
    if (!known.length) { tab = 'overview'; }
    S.tab = tab;
    S.spiritSel = null;
    S.charaSel = (tab === 'charas' && parts[1]) ? decodeURIComponent(parts[1]) : null;
    S.charaPanel = (tab === 'charas' && parts[2]) ? parts[2] : null;
    S.pieceSel = (tab === 'pieces' && parts[1]) ? decodeURIComponent(parts[1]) : null;
    S.deckSel = (tab === 'decks' && parts[1]) ? decodeURIComponent(parts[1]) : null;
    S.chapterMap = (tab === 'chapters' && parts[1]) ? decodeURIComponent(parts[1]) : null;
    S.sectionSel = (tab === 'chapters' && parts[2]) ? decodeURIComponent(parts[2]) : null;
    S.eventSel = (tab === 'events' && parts[1]) ? decodeURIComponent(parts[1]) : null;
    if (!S.eventSel) { S.branchPoint = null; }
    if (tab === 'items') {
      var mode = parts[1] || '';
      if (mode === 'timeline') {
        S.itemsNav = { family: null, group: null, itemMode: 'timeline',
          scope: (S.itemsNav && S.itemsNav.scope) || 'player',
          timelineKey: parts[2] ? decodeURIComponent(parts[2]) : null,
          timelineItems: null, timelineNames: {}, timelineLabel: null };
      } else if (mode === 'family') {
        S.itemsNav = { family: parts[2] ? decodeURIComponent(parts[2]) : null,
          group: parts[3] ? decodeURIComponent(parts[3]) : null,
          scope: (S.itemsNav && S.itemsNav.scope) || 'player', itemMode: 'family' };
      }
      S.page.items = { offset: 0, q: '', sort: 'id' };
    }
    SCROLL.key = null;
    SCROLL.y = 0;
    // 换了视图，同一路径上的框已经是另一件事，基线必须跟着换。
    resetKeepBaseline();
    renderTabs();
    render();
  }

  // 点击不会把页面弹回顶部：同一视图内重绘时记住并恢复滚动位置。
  var SCROLL = { key: null, y: 0, ready: false };

  function viewKey() {
    var page = S.page[S.tab] || {};
    return [S.tab, S.charaSel || '', S.charaPanel || '', S.itemsNav.family || '',
      S.itemsNav.group || '', page.offset || 0, page.q || ''].join('|');
  }

  function windowScrollY() {
    return window.pageYOffset || document.documentElement.scrollTop || document.body.scrollTop || 0;
  }

  function restoreScroll(epoch) {
    var y = SCROLL.key === viewKey() ? SCROLL.y : 0;
    window.scrollTo(0, y);
    SCROLL.ready = true;
    if (!y) { return; }
    // 内容高度在下一帧才稳定（图片 / SVG 布局），再校一次。
    window.requestAnimationFrame(function () {
      if (epoch !== renderEpoch) { return; }
      var max = Math.max(document.body.scrollHeight, document.documentElement.scrollHeight);
      window.scrollTo(0, Math.min(y, Math.max(0, max - window.innerHeight)));
    });
  }

  // Only the latest navigation may paint. Let older reads finish without touching the visible form.
  var renderEpoch = 0;
  function paintCurrent(promise, draw) {
    var epoch = renderEpoch;
    return promise.then(function (value) {
      if (epoch === renderEpoch) { return draw(value); }
    });
  }

  // ------------------------------------------------------------ 未提交输入的保全
  //
  // 编辑后有些页面要整块重绘（推导值太多，细粒度同步不可靠）。
  // 重绘会冲掉用户正在填但还没点「应用」的输入框。
  // 这里在重绘前把「改过但没提交」的值记下来，重绘后按同样的键写回去。
  //
  // 规则（对每个可输入元素一视同仁，不依赖谁给它加过属性）：
  //   1. 扫描 $('main') 下**全部** input / select / textarea，排除按钮类和搜索框；
  //   2. 键 = 定位路径。结构没变时同一个框得到同一个键，行序变了也不受影响；
  //   3. 基线存在 JS 里，不能存 DOM——重绘时 DOM 整个被 innerHTML 换掉，
  //      写在旧节点上的 data-initial 会跟着一起消失（这是原来失效的真因）；
  //   4. 只有「值 ≠ 基线」的框才回写，没动过的框保持页面渲染出来的新值。

  // 不参与保全的控件：按钮类，以及用输入的搜索/筛选框（它们自带 change 事件重绘，
  // 回写会和用户的连续输入打架）。
  var KEEP_SKIP = 'button, [type=button], [type=submit], [type=reset], [type=checkbox],'
    + ' [type=radio], [type=file], [type=hidden], [data-search], [data-filter],'
    + ' [data-global-search], [data-tl-search], [data-tl-filter],'
    + ' [data-keyword-filter], [data-pick-keyword], [data-search-input]';

  function keepableInputs(root) {
    if (!root) { return []; }
    return Array.prototype.slice.call(
      root.querySelectorAll('input, select, textarea')
    ).filter(function (node) {
      return !node.matches(KEEP_SKIP) && !node.disabled;
    });
  }

  // 结构路径：从 main 往下按「同类兄弟里的第几个」逐级拼。重绘后同样的结构
  // 得到同样的路径；某个区块消失时它的路径自然消失，不会串到别处。
  //
  // 计数必须跳过非同类兄弟继续往前数，不能遇到不同标签就停：
  // <input><span><input> 这种行里，第二个 input 若只往回看一步就会和第一个
  // 撞成同一个序号。
  function inputKeepKey(node, root) {
    var parts = [];
    var cur = node;
    while (cur && cur !== root && cur.parentNode) {
      var index = 0;
      var prev = cur.previousElementSibling;
      while (prev) {
        if (prev.tagName === cur.tagName) { index += 1; }
        prev = prev.previousElementSibling;
      }
      parts.unshift(cur.tagName.toLowerCase() + ':' + index);
      cur = cur.parentNode;
    }
    // type 参与键：同一位置从 number 换成 text 的框不该继承旧值。
    return (node.getAttribute('type') || node.tagName.toLowerCase())
      + '|' + parts.join('>');
  }

  function readKeepValue(node) {
    if (node.type === 'checkbox' || node.type === 'radio') {
      return node.checked ? '1' : '0';
    }
    return String(node.value);
  }

  function applyKeepValue(node, value) {
    if (node.type === 'checkbox' || node.type === 'radio') {
      node.checked = value === '1';
      return;
    }
    if (String(node.value) !== String(value)) { node.value = value; }
  }

  // 基线随视图切换重置：换了页签/详情，同一路径上的框已经是另一件事。
  var KEEP = { view: null, baseline: null };

  function resetKeepBaseline() {
    KEEP.view = viewKey();
    KEEP.baseline = null;
  }

  // 拿当前这一屏的基线；第一次见到这一屏时现取（此时用户还没开始改）。
  function keepBaseline() {
    var key = viewKey();
    if (KEEP.view !== key || !KEEP.baseline) {
      KEEP.view = key;
      KEEP.baseline = {};
    }
    return KEEP.baseline;
  }

  // 每次渲染完成后调用：把这一屏渲染出来的值定为基线。
  //
  // 必须每次覆盖，不能"只记第一次"：否则一次输入之后基线永远停在旧值，
  // 那个框会一直被判定为"脏"，重绘时被无限回写——
  // 典型表现就是「改成 10 再点全部清零」，服务端已经写 0，
  // 输入框却被旧值 10 覆盖回去，看起来清零无效。
  function seedKeepBaseline() {
    var root = $('main');
    var baseline = keepBaseline();
    keepableInputs(root).forEach(function (node) {
      baseline[inputKeepKey(node, root)] = readKeepValue(node);
    });
  }

  function snapshotDirtyInputs() {
    var root = $('main');
    var baseline = keepBaseline();
    var out = [];
    keepableInputs(root).forEach(function (node) {
      var id = inputKeepKey(node, root);
      var current = readKeepValue(node);
      if (!Object.prototype.hasOwnProperty.call(baseline, id)) {
        // 这一屏里新出现的框（比如刚展开一块）：以它现在的值当基线
        baseline[id] = current;
        return;
      }
      if (current === baseline[id]) { return; }
      out.push({ key: id, value: current });
    });
    return out;
  }

  // 局部刷新（只换一块 innerHTML）也要保住这一块里的输入。
  // 用 holder 当根算键，作用域天然隔离，不会和页面别处的同构路径撞。
  function withLocalKeep(holder, redraw) {
    if (!holder) { return redraw(); }
    var before = {};
    keepableInputs(holder).forEach(function (node) {
      before[inputKeepKey(node, holder)] = readKeepValue(node);
    });
    return redraw().then(function (value) {
      keepableInputs(holder).forEach(function (node) {
        var id = inputKeepKey(node, holder);
        if (!Object.prototype.hasOwnProperty.call(before, id)) { return; }
        if (readKeepValue(node) !== before[id]) { applyKeepValue(node, before[id]); }
      });
      return value;
    });
  }

  function restoreDirtyInputs(saved) {
    var root = $('main');
    var restored = {};
    if (saved && saved.length) {
      keepableInputs(root).forEach(function (node) {
        var id = inputKeepKey(node, root);
        for (var i = 0; i < saved.length; i++) {
          if (saved[i].key !== id) { continue; }
          applyKeepValue(node, saved[i].value);
          restored[id] = true;
          break;
        }
      });
    }
    // 回写完之后补基线：新渲染出来的框如果没有旧值，就以新值为基线，
    // 否则下一轮会把「服务端推过来的新值」误判成用户输入。
    var baseline = keepBaseline();
    keepableInputs(root).forEach(function (node) {
      var id = inputKeepKey(node, root);
      if (restored[id]) { return; }
      if (!Object.prototype.hasOwnProperty.call(baseline, id)) {
        baseline[id] = readKeepValue(node);
      } else if (saved && saved.some(function (s) { return s.key === id; })) {
        baseline[id] = readKeepValue(node);
      }
    });
  }

  function render() {
    var epoch = ++renderEpoch;
    // 同一视图重绘时，把用户改过但没提交的输入值带过去。
    // 换视图（页签/详情切换）时不带，那些框本来就是新的。
    var keepKeyNow = viewKey();
    var savedInputs = (SCROLL.key === keepKeyNow) ? snapshotDirtyInputs() : [];
    if (!S.status || !S.status.loaded) {
      $('main').innerHTML = '<div class="empty" id="emptyHint">请先打开一个存档 zip。</div>';
      return;
    }
    syncHash();
    var nextKey = viewKey();
    // 只在内容完整时读取当前滚动位置；连续点击期间的「加载中」不会把 y 冲成 0。
    if (SCROLL.key === nextKey && SCROLL.ready) { SCROLL.y = windowScrollY(); }
    if (SCROLL.key !== nextKey) { SCROLL.y = 0; }
    SCROLL.key = nextKey;
    SCROLL.ready = false;
    var host = $('main');
    host.innerHTML = '<div class="empty">加载中…</div>';
    var task = Promise.resolve();
    switch (S.tab) {
      case 'overview': task = renderOverview(); break;
      case 'resources': task = renderResources(); break;
      case 'items': task = renderItems(); break;
      case 'charas': task = renderCharas(); break;
      case 'pieces': task = renderPieces(); break;
      case 'decks': task = renderDecks(); break;
      case 'quests': task = renderQuests(); break;
      case 'events': task = renderEvents(); break;
      case 'chapters': task = renderChapters(); break;
      case 'challenges': task = renderChallenges(); break;
      case 'gifts': task = renderGifts(); break;
      case 'raw': task = renderRaw(); break;
      default: task = Promise.resolve();
    }
    return task.then(function () {
      if (epoch !== renderEpoch) { return; }
      restoreDirtyInputs(savedInputs);
      seedKeepBaseline();
      restoreScroll(epoch);
    }, function (error) {
      if (epoch !== renderEpoch) { return; }
      host.innerHTML = '<div class="empty">加载失败：' + esc(error.message) + '</div>';
      restoreScroll(epoch);
    });
  }

  // ------------------------------------------------------------ 编辑

  // onDone: 局部刷新回调。给了它就只更新那一块，不整页重绘——
  // 整页重绘会把树状图的滚动位置和 details 展开状态一起冲掉。
  function edit(ops, onDone) {
    if (S.busy) { return Promise.resolve(false); }
    S.busy = true;
    return api('/api/edit', { ops: ops }).then(function (result) {
      S.busy = false;
      if (result.noop) { toast('数值没有变化'); return false; }
      var extras = [];
      if (result.rewardDone) { extras.push('首通奖励 ' + result.rewardDone + ' 条'); }
      if (result.missions) { extras.push('任务条件 ' + result.missions + ' 条'); }
      if (result.challengeRows) { extras.push('活动任务 ' + result.challengeRows + ' 条'); }
      toast('已应用 ' + result.changed.length + ' 处改动'
        + (extras.length ? '（含 ' + extras.join('、') + '）' : '') + '（未落盘）', 'ok');
      return refreshStatus().then(function () {
        if (typeof onDone === 'function') {
          // 回调可能返回 Promise（局部刷新在等接口），也可能只是同步改状态
          var done = onDone(result);
          if (done && typeof done.then === 'function') {
            return done.then(function () { return true; });
          }
          return true;
        }
        render();
        return true;
      });
    }).catch(function (error) {
      S.busy = false;
      fail(error);
      return false;
    });
  }

  // Only typed decimal integers may change a quantity. An empty number field
  // can also mean the browser is still holding an incomplete token (e.g. "1e").
  // 写入框留空时不要写库：空和 0 是两件事。
  // 返回 null 表示"用户没填"，调用方直接放弃本次操作。
  function readRequiredInteger(input, minimum, maximum) {
    var field = typeof input === 'string' ? null : input;
    var raw = field ? field.value : input;
    if (!String(raw).trim()) {
      fail(new Error('先在输入框里填一个新值'));
      if (field) { field.focus(); }
      return null;
    }
    return readInteger(input, minimum, maximum);
  }

  function readInteger(input, minimum, maximum) {
    var field = typeof input === 'string' ? null : input;
    var raw = (field ? field.value : input).trim();
    if (minimum == null) { minimum = field && field.min ? Number(field.min) : 0; }
    if (maximum == null) { maximum = field && field.max ? Number(field.max) : null; }
    var value = Number(raw);
    if ((field && field.validity && field.validity.badInput) || !/^[0-9]+$/.test(raw)
        || !Number.isSafeInteger(value) || value < minimum || (maximum != null && value > maximum)) {
      fail(new Error('请输入' + minimum + (maximum == null ? '或以上' : '至' + maximum) + '的整数'));
      if (field) { field.focus(); }
      return null;
    }
    return value;
  }

  function bindNumberRows(root, handler) {
    root.querySelectorAll('[data-apply]').forEach(function (button) {
      button.addEventListener('click', function () {
        var row = button.closest('[data-spec]');
        if (!row) { return; }
        handler(JSON.parse(row.getAttribute('data-spec')), row, button);
      });
    });
  }

  // ------------------------------------------------------------ 分页（渲染后统一绑定）

  function pagerHtml(total, limit, page) {
    var offset = page.offset || 0;
    var html = '<div class="pager">';
    html += '<button class="mini" data-page="prev"' + (offset <= 0 ? ' disabled' : '') + '>上一页</button>';
    html += '<span>' + (total === 0 ? 0 : offset + 1) + ' – ' + Math.min(offset + limit, total) + ' / ' + total + '</span>';
    html += '<button class="mini" data-page="next"' + (offset + limit >= total ? ' disabled' : '') + '>下一页</button>';
    return html + '</div>';
  }

  function bindPager(tabId, limit, reload) {
    var page = pageOf(tabId);
    var prev = $('main').querySelector('[data-page="prev"]');
    var next = $('main').querySelector('[data-page="next"]');
    if (prev && !prev.disabled) {
      prev.addEventListener('click', function () {
        page.offset = Math.max(0, (page.offset || 0) - limit);
        reload();
      });
    }
    if (next && !next.disabled) {
      next.addEventListener('click', function () {
        page.offset = (page.offset || 0) + limit;
        reload();
      });
    }
  }

  // 搜索框：只在「提交」时生效，不做实时搜索。
  //
  // 实时搜索要求列表容器与搜索框分离——本项目所有内容都在 #main 里，
  // 每次刷新都会整块重建 DOM，输入框必然被销毁，焦点与输入法组字状态
  // 随之丢失。在“打字时自动刷新”和“刷新时保住输入框”之间做任何折中，
  // 都只是把断裂推迟一帧，用户仍会打到一半被打断。
  //
  // 所以这里回到最朴素的方式：输入框只负责收集文本，按回车或点「搜索」
  // 才发起一次刷新，刷新后输入框重建但内容由 page.q 回填，视觉上连续。
  function searchBox(tabId, placeholder, reload) {
    var page = pageOf(tabId);
    var input = $('main').querySelector('[data-search]');
    if (!input) { return; }
    input.value = page.q || '';

    function submit() {
      var value = input.value.trim();
      if (value === (page.q || '')) { return; }
      page.q = value;
      page.offset = 0;
      reload();
    }

    // 按钮由这里生成，不依赖各页面模板先写好。
    // 移动端软键盘不保证有回车键，没有这个按钮就没法提交。
    var go = document.createElement('button');
    go.className = 'mini';
    go.type = 'button';
    go.textContent = '搜索';
    input.parentNode.insertBefore(go, input.nextSibling);
    go.addEventListener('click', submit);

    input.addEventListener('keydown', function (event) {
      if (event.key !== 'Enter') { return; }
      event.preventDefault();
      submit();
    });
  }


  // ------------------------------------------------------------ 概览

  function renderOverview() {
    return paintCurrent(api('/api/overview?diff=0'), function (data) {
      var player = data.player;
      var currency = data.currency;
      var counts = data.counts;
      var archive = data.archive;
      var html = '<div class="cards">';
      html += card('玩家', [['昵称', player.loginName], ['等级', player.level], ['经验', player.exp],
        ['升级所需', player.expForNext], ['卡组', player.deckType], ['创建', player.createdAt]]);
      html += card('货币与资源', [['金币（riche）', currency.riche], ['魔法石', currency.money],
        ['礼物魔法石', currency.presentedMoney], ['协助Pt', currency.yell], ['镜币', currency.arenaCoin],
        ['扭蛋券', currency.gachaTicket]]);
      html += card('进度', [['已通关任务', counts.questCleared + ' / ' + counts.quest],
        ['可玩小节', counts.sectionCanPlay + ' / ' + counts.section],
        ['已通章节', counts.chapterCleared + ' / ' + counts.chapter],
        ['角色 / 卡片', counts.chara + ' / ' + counts.card], ['记忆结晶', counts.piece],
        ['养成素材', counts.gift]]);
      html += card('存档容器', [['模板', archive.template], ['标签', archive.label],
        ['revision', archive.revision], ['分片', archive.parts + ' 片 · bank ' + archive.bank],
        ['profile 字节', archive.profileBytes], ['存储编码', archive.encoding || 'raw']]);
      html += '</div>';

      html += '<section class="panel"><h2>脱战'
        + (data.battle && data.battle.stuck ? ' <span class="tag warn">有未完成的战斗</span>' : '')
        + '</h2><p class="small">异常退出或战斗中断后，存档里可能残留未完成的战斗'
        + '（<code>battleSession</code> 与 <code>gameUser.userQuestBattleResultId</code>），'
        + '游戏会反复要求续战甚至进不去。点下面按钮把这次战斗清掉：只丢掉未完成的那一场，'
        + '已结算的战斗记录、奖励与关卡进度都不动。</p>'
        + '<div class="row"><button class="mini" data-battle-clear>清除未完成战斗（脱战）</button></div></section>';

      html += '<section class="panel"><h2>只读与推算规则</h2><p class="small">'
        + '卡片与记忆结晶的 attack / defense / hp 由等级、突破按游戏公式推算，不能直接改；'
        + '以下集合本编辑器完全不动：' + esc((data.readonly.collections || []).join('、')) + '</p>'
        + '<p class="small">成长数据：卡片 ' + esc(String(data.masters.cards)) + ' 条、结晶 '
        + esc(String(data.masters.pieces)) + ' 条；主数据：道具 ' + esc(String(data.catalog.items))
        + '、角色 ' + esc(String(data.catalog.chara)) + '、卡 ' + esc(String(data.catalog.cards))
        + '、结晶 ' + esc(String(data.catalog.pieces)) + '</p></section>';

      html += '<section class="panel"><h2>状态点</h2><table><thead><tr><th>ID</th><th>含义</th><th>当前</th></tr></thead><tbody>';
      data.status.forEach(function (row) {
        html += '<tr><td>' + esc(row.statusId) + '</td><td>' + esc(row.label) + '</td><td class="num">'
          + fmt(row.point) + '</td></tr>';
      });
      html += '</tbody></table></section>';
      $('main').innerHTML = html;
      var battleClear = $('main').querySelector('[data-battle-clear]');
      if (battleClear) {
        battleClear.addEventListener('click', function () {
          edit([{ op: 'battle.clear' }]);
        });
      }
    });
  }

  function card(title, rows) {
    var html = '<div class="card"><h3>' + esc(title) + '</h3>';
    rows.forEach(function (pair) {
      html += '<div class="kv"><span>' + esc(pair[0]) + '</span><strong>' + fmt(pair[1]) + '</strong></div>';
    });
    return html + '</div>';
  }

  // ------------------------------------------------------------ 资源与状态

  function arenaRow(label, field, data) {
    return '<div class="kv"><span>' + esc(label) + '</span><span class="statEdit">'
      + '<input data-res-arena-field="' + field + '" type="number" min="0" value="'
      + esc(data[field] === null || data[field] === undefined ? 0 : data[field]) + '">'
      + '<button class="mini" data-res-arena-save="' + field + '">应用</button></span></div>';
  }

  function renderResources() {
    return paintCurrent(Promise.all([api('/api/overview?diff=0'), api('/api/view/status'),
      api('/api/view/arena').catch(function () { return {}; })]), function (results) {
      var data = results[0];
      var statusRows = results[1].rows;
      var currency = data.currency;
      var player = results[1].player || {};
      var arena = results[2] || {};
      var html = '<section class="panel"><h2>竞技场</h2><div class="kvList">'
        + arenaRow('自由积分', 'freeRankArenaPoint', arena)
        + '<div class="kv"><span>当前段位（只读）</span><strong>'
        + esc(arena.currentFreeRankClassType || '—') + '</strong></div>'
        + arenaRow('排名赛积分', 'rankingArenaPoint', arena)
        + arenaRow('排名赛总场次', 'currentRankingTotalBattleCount', arena)
        + arenaRow('镜界对战总场次', 'currentRankMatchTotalBattleCount', arena)
        + '</div><p class="small">段位由积分推算，改了积分后进游戏会重新计算，'
        + '所以这里不提供直接改段位。</p></section>'
        + '<section class="panel"><h2>玩家</h2>'
        + textField({ op: 'player.set', field: 'loginName', valueKey: 'value', value: player.loginName }, '昵称（user.loginName）')
        + textField({ op: 'player.set', field: 'comment', valueKey: 'value', value: player.comment }, '简介（gameUser.comment）')
        + '<p class="small">玩家 ID 是 ' + esc(player.userId) + '（不可修改）。</p></section>';
      html += '<section class="panel"><h2>货币 / 关键资源</h2><p class="small">'
        + '名称取自官方主数据；修改后即时写入内存，点右上「另存为…」才产出新存档。</p>';
      var money = [
        ['riche', '金币（gameUser.riche）', currency.riche],
        ['MONEY', '魔法石（MONEY）', currency.money],
        ['PRESENTED_MONEY', '礼物魔法石（PRESENTED_MONEY）', currency.presentedMoney],
        ['YELL', '协助Pt（YELL）', currency.yell],
        ['ARENA_COIN', '镜币（ARENA_COIN）', currency.arenaCoin],
        ['PRISM', '魔法晶片（PRISM）', currency.prism],
        ['GACHA_TICKET', '扭蛋券（GACHA_TICKET）', currency.gachaTicket],
        ['SCENEZERO_PLAY_TICKET', '回溯灯泡（SCENEZERO_PLAY_TICKET）', currency.sceneZeroTicket]
      ];
      money.forEach(function (row) {
        html += numberRow({ op: 'money.set', kind: row[0], valueKey: 'value', value: row[2] }, row[1]);
      });
      html += '</section>';

      var medals = results[1].groupBattleMedals || [];
      if (medals.length) {
        html += '<section class="panel"><h2>心魔奖章（团战奖章） <span class="small">'
          + medals.length + ' 项</span></h2>'
          + '<p class="small">每个团战活动一种奖章，改数量即时生效；没有的活动显示 0，填数字即可发放。</p>'
          + '<details><summary class="small">展开 / 收起各项数量</summary>';
        medals.forEach(function (row) {
          html += numberRow({ op: 'item.set', itemId: row.itemId, valueKey: 'quantity', value: row.quantity },
            row.name + '（活动 ' + row.eventId + '）');
        });
        html += '</details></section>';
      }

      html += '<section class="panel"><h2>状态点（AP / BP / CP / RP 与属性强化）</h2>';
      var maxOf = {};
      statusRows.forEach(function (row) {
        if (row.maxOf) { maxOf[row.maxOf] = row.statusId; }
      });
      // 只有「被主项当作上限引用」的 MAX_* 才隐藏（值显示在主行的上限里）；MAX_FOLLOW 这类独立项要保留
      var usedAsMax = {};
      statusRows.forEach(function (row) { if (row.maxOf) { usedAsMax[row.maxOf] = true; } });
      statusRows.forEach(function (row) {
        if (usedAsMax[row.statusId]) { return; }
        var spec = { op: 'status.set', statusId: row.statusId, valueKey: 'point' };
        var maxRow = row.maxOf
          ? statusRows.filter(function (item) { return item.statusId === row.maxOf; })[0]
          : null;
        var html2 = '<div class="fieldRow" data-spec=\'' + esc(JSON.stringify(spec)) + '\'>'
          + '<label>' + esc(row.statusId) + ' · ' + esc(row.label) + '</label>'
          // 当前值只读显示，写入框留空：合成一个框时输入缓存会把服务端新值顶掉。
          + '<span class="num" data-real>' + fmt(row.point) + '</span>'
          + '<input data-field type="number" min="0" placeholder="新值" value="">';
        if (maxRow) {
          html2 += '<span class="small">上限 ' + fmt(maxRow.point) + '</span>'
            + '<input data-max-field type="number" min="0" placeholder="新上限" value="">';
        }
        html2 += '<button class="mini" data-apply>应用</button></div>';
        html += html2;
      });
      html += '<div class="toolbar" style="margin-top:12px">'
        + '<button data-preset="ap">AP / BP 拉满</button>'
        + '<button data-preset="arena">CP / RP 拉满</button></div></section>';

      $('main').innerHTML = html;
      bindNumberRows($('main'), function (spec, row) {
        var input = row.querySelector('[data-field]');
        if (input && input.type === 'text') {
          var textOp = JSON.parse(JSON.stringify(spec));
          textOp[spec.valueKey || 'value'] = input.value;
          edit([textOp]);
          return;
        }
        var value = readRequiredInteger(input);
        if (value === null) { return; }
        var op = JSON.parse(JSON.stringify(spec));
        op[spec.valueKey] = value;
        var maxInput = row.querySelector('[data-max-field]');
        if (maxInput && (maxInput.value !== '' || maxInput.validity.badInput)) {
          op.maxPoint = readRequiredInteger(maxInput);
          if (op.maxPoint === null) { return; }
        }
        edit([op]);
      });
      $('main').querySelectorAll('[data-preset]').forEach(function (button) {
        button.addEventListener('click', function () {
          var kind = button.getAttribute('data-preset');
          var ops = [];
          if (kind === 'ap') {
            ops.push({ op: 'status.set', statusId: 'ACP', point: 999, maxPoint: 999 });
            ops.push({ op: 'status.set', statusId: 'BTP', point: 999, maxPoint: 999 });
          } else {
            ops.push({ op: 'status.set', statusId: 'CP', point: 999, maxPoint: 999 });
            ops.push({ op: 'status.set', statusId: 'RP', point: 999, maxPoint: 999 });
          }
          edit(ops);
        });
      });
    });
  }

  function textField(spec, label) {
    return '<div class="fieldRow" data-spec=\'' + esc(JSON.stringify(spec)) + '\'>'
      + '<label>' + esc(label) + '</label>'
      + '<input data-field type="text" value="'
      + esc(spec.value === null || spec.value === undefined ? '' : spec.value) + '">'
      + '<button class="mini" data-apply>应用</button></div>';
  }

  // 当前值只读显示，写入框留空。
  // 一个框既显示服务端值又缓存用户输入，重绘后会把新值顶回旧值。
  function numberRow(spec, label, extra) {
    var shown = (spec.value === null || spec.value === undefined) ? '—' : fmt(spec.value);
    return '<div class="fieldRow" data-spec=\'' + esc(JSON.stringify(spec)) + '\'>'
      + '<label>' + esc(label) + '</label>'
      + '<span class="num" data-real>' + esc(shown) + '</span>'
      + '<input data-field type="number" min="0" placeholder="新值" value="">'
      + (extra || '') + '<button class="mini" data-apply>应用</button></div>';
  }

  // ------------------------------------------------------------ 页内选择器（模态框）

  var pickerOpener = null, previewOpener = null, inertForDialog = [];
  function topDialog() { return $('previewModal') || ($('modal').classList.contains('show') ? $('modal') : null); }
  function syncDialogLayer() {
    inertForDialog.forEach(function (node) { node.inert = false; });
    inertForDialog = [];
    var active = topDialog();
    if (!active) { return; }
    Array.prototype.forEach.call(document.body.children, function (node) {
      if (node !== active && node.id !== 'toast' && node.tagName !== 'SCRIPT' && !node.inert && 'inert' in node) {
        node.inert = true; inertForDialog.push(node);
      }
    });
  }
  function focusInView(node) {
    if (node && node.isConnected && !node.disabled && node.getClientRects().length) {
      node.focus({ preventScroll: true }); return document.activeElement === node;
    }
    return false;
  }
  function dialogKeys(event) {
    var layer = topDialog(); if (!layer || event.isComposing || event.keyCode === 229) { return; }
    if (event.key === 'Escape') {
      event.preventDefault();
      if (layer.id === 'previewModal') { closePreview(); } else { closeModal(); }
    } else if (event.key === 'Tab') {
      var nodes = layer.querySelectorAll('button:not(:disabled),input:not(:disabled),select:not(:disabled),textarea:not(:disabled),a[href],[tabindex]');
      var first = null, last = null, i;
      for (i = 0; i < nodes.length; i++) {
        if (nodes[i].tabIndex >= 0 && nodes[i].getClientRects().length) { first = nodes[i]; break; }
      }
      for (i = nodes.length - 1; i >= 0; i--) {
        if (nodes[i].tabIndex >= 0 && nodes[i].getClientRects().length) { last = nodes[i]; break; }
      }
      if (first && (!layer.contains(document.activeElement) || (event.shiftKey ? document.activeElement === first : document.activeElement === last))) {
        event.preventDefault(); (event.shiftKey ? last : first).focus();
      }
    }
  }

  var cancelPickerRead = null;
  function resetPickerRead() {
    if (cancelPickerRead) { cancelPickerRead(); cancelPickerRead = null; }
  }

  function closeModal() {
    var host = $('modal');
    if (!host.classList.contains('show')) { return; }
    resetPickerRead();
    host.classList.remove('show');
    syncDialogLayer();
    if (!focusInView(pickerOpener)) { focusInView(document.querySelector('#tabs .active')); }
    pickerOpener = null;
    host.setAttribute('aria-hidden', 'true');
    $('modalSearch').oninput = null;
  }

  function openModal(title, placeholder, searchable) {
    var host = $('modal');
    if (!host.classList.contains('show')) { pickerOpener = document.activeElement; }
    host.classList.toggle('picker-searchable', searchable);
    host.querySelector('[role="dialog"]').setAttribute('aria-labelledby', 'modalTitle');
    $('modalTitle').textContent = title;
    var input = $('modalSearch');
    input.classList.toggle('hidden', !searchable);
    input.value = '';
    input.placeholder = placeholder || '搜索名称或 ID';
    $('modalMeta').textContent = '';
    $('modalBody').innerHTML = '<div class="empty">加载中…</div>';
    host.classList.add('show');
    host.setAttribute('aria-hidden', 'false');
    syncDialogLayer();
    focusInView(searchable ? input : $('modalClose'));
    return host;
  }

  /* config: { title, placeholder, load(q), meta(data), render(rows), bind(host, rows) } */
  function openPicker(config) {
    resetPickerRead();
    openModal(config.title, config.placeholder, config.search !== false);
    var generation = 0, timer = null, active = true, offset = 0, focusPage = false;
    cancelPickerRead = function () {
      active = false;
      clearTimeout(timer);
      $('modalBody')._reload = null;
    };
    function search(delay) {
      if (!active) { return; }
      var request = ++generation, query = $('modalSearch').value.trim();
      clearTimeout(timer);
      // A changed query invalidates the old Add buttons even during debounce.
      $('modalMeta').textContent = '';
      $('modalBody').innerHTML = '<div class="empty">加载中…</div>';
      if (delay) { timer = setTimeout(function () { load(query, request); }, delay); }
      else { load(query, request); }
    }
    function current(request) { return active && request === generation; }
    function load(query, request) {
      if (!current(request)) { return; }
      config.load(query, offset, config.pageSize).then(function (data) {
        if (!current(request)) { return; }
        $('modalMeta').textContent = config.meta ? config.meta(data) : '';
        var rows = (data && data.rows) || [];
        if (!rows.length && !config.renderEmpty) {
          $('modalBody').innerHTML = '<div class="empty">没有匹配项</div>';
          return;
        }
        $('modalBody').innerHTML = config.render(rows, data);
        if (config.pageSize && data.total > config.pageSize) {
          var pages = Math.ceil(data.total / config.pageSize), options = '';
          for (var p = 0; p < pages; p++) {
            var start = p * config.pageSize;
            options += '<option value="' + start + '"' + (start === data.offset ? ' selected' : '')
              + '>第 ' + (p + 1) + ' / ' + pages + ' 页</option>';
          }
          var body = $('modalBody');
          body.insertAdjacentHTML('afterbegin', '<div class="toolbar"><label>页码 <select data-roster-page>'
            + options + '</select></label></div>');
          var page = body.querySelector('[data-roster-page]');
          if (focusPage) { body.scrollTop = 0; page.focus(); focusPage = false; }
          page.addEventListener('change', function () {
            offset = Number(page.value); focusPage = true; search(0);
          });
        }
        if (config.bind) { config.bind($('modalBody'), rows, data); }
      }).catch(function (error) {
        if (!current(request)) { return; }
        $('modalBody').innerHTML = '<div class="empty">加载失败：' + esc(error.message) + '</div>';
      });
    }
    // Search and filter changes start a new result set; a page choice alone keeps the offset.
    function restart(delay) { offset = 0; focusPage = false; search(delay); }
    $('modalSearch').oninput = function () { restart(240); };
    $('modalBody')._reload = function () { restart(0); };
    search(0);
  }

  function tileHtml(icon, name, idText, bodyHtml, tagsHtml) {
    return '<div class="tile">'
      + (icon ? icon : '<img class="icon missing" alt="">')
      + '<div class="name" title="' + esc(name) + '">' + esc(name) + '</div>'
      + '<div class="id">' + esc(idText || '') + '</div>'
      + (tagsHtml ? '<div class="tags">' + tagsHtml + '</div>' : '')
      + bodyHtml
      + '</div>';
  }

  function statLine(items) {
    var html = '<div class="stat">';
    items.forEach(function (pair) {
      html += '<span>' + esc(pair[0]) + '</span><b>' + fmt(pair[1]) + '</b>';
    });
    return html + '</div>';
  }

  // ------------------------------------------------------------ 道具

  function itemCrumb() {
    var nav = S.itemsNav || (S.itemsNav = { family: null, group: null });
    var html = '<div class="crumbs">';
    html += '<button class="mini" data-crumb="root"' + (nav.family ? '' : ' disabled') + '>全部分类</button>';
    if (nav.family) {
      html += '<span>›</span><button class="mini" data-crumb="family">'
        + esc(nav.familyLabel || nav.family) + '</button>';
    }
    if (nav.group) {
      html += '<span>›</span><span class="small">' + esc(nav.groupLabel || nav.group) + '</span>';
    }
    return html + '</div>';
  }

  function bindCrumb() {
    var nav = S.itemsNav || (S.itemsNav = { family: null, group: null });
    var root = $('main').querySelector('[data-crumb="root"]');
    if (root) {
      root.addEventListener('click', function () {
        S.itemsNav = { family: null, group: null, scope: nav.scope || 'player' };
        S.page.items = { offset: 0, q: '', sort: 'id' };
        render();
      });
    }
    var family = $('main').querySelector('[data-crumb="family"]');
    if (family) {
      family.addEventListener('click', function () {
        nav.group = null;
        S.page.items = { offset: 0, q: '', sort: 'id' };
        render();
      });
    }
  }

  function renderItems() {
    var nav = S.itemsNav || (S.itemsNav = { family: null, group: null });
    if (nav.search) { return renderItemList(null); }
    if (nav.timelineItems) { return renderTimelineItems(); }
    if (nav.itemMode === "timeline") { return renderTimelineTab(); }
    if (!nav.family) { return renderItemFamilies(); }
    if (!nav.group) { return renderItemGroups(nav.family); }
    return renderItemList(nav.group);
  }

  // 道具页常驻操作栏：两个浏览模式 + 时间线视图的快捷操作，任何层级都在
  // 一级：浏览模式选项卡（分类 / 时间线），只放这两个
  function itemActionBar(scope, mode) {
    return '<div class="itemBar">'
      + '<div class="itemBarModes">' + itemModeTabs(scope, mode) + '</div>'
      + '</div>';
  }

  // 二级：时间线浏览自己的子操作栏（日历选择器是它的子功能）
  function timelineSubBar(scope) {
    var nav = S.itemsNav || {};
    var html = '<div class="itemSubBar">'
      + '<span class="subBarLabel">时间线</span>'
      + '<button class="mini" data-bar-calendar>' + (nav.timelineItems ? '重新选择日期' : '按日期选择活动')
      + '</button>'
      + '<button class="mini' + (nav.timelineItems ? '' : ' active') + '" data-bar-timeline>全部活动</button>';
    if (nav.timelineItems) {
      html += '<span class="subBarPath">› ' + esc(nav.timelineLabel || nav.timelineKey || '') + '</span>';
    }
    html += '</div>';
    return html;
  }

  function bindItemActionBar(scope, pickerScope) {
    var bar = $('main').querySelector('.itemBar');
    if (!bar) { return; }
    bindItemModes();
    var sub = $('main').querySelector('.itemSubBar');
    if (!sub) { return; }
    var calendar = sub.querySelector('[data-bar-calendar]');
    if (calendar) {
      calendar.addEventListener('click', function () {
        openTimelinePicker(function (row, names) {
          if (!row) { return; }
          S.itemsNav = { family: null, group: null, scope: pickerScope || 'all', itemMode: 'timeline',
            timelineKey: row.key, timelineItems: row.items, timelineNames: names,
            timelineLabel: row.label || row.key };
          S.page.items = { offset: 0, q: '', sort: 'qty' };
          render();
        });
      });
    }
    var overview = sub.querySelector('[data-bar-timeline]');
    if (overview) {
      overview.addEventListener('click', function () {
        S.itemsNav = { family: null, group: null,
          scope: (S.itemsNav && S.itemsNav.scope) || 'player', itemMode: 'timeline' };
        S.page.items = { offset: 0, q: '', sort: 'id' };
        render();
      });
    }
  }

  function itemModeTabs(scope, active) {
    function tab(mode, label) {
      return '<button class="itemMode' + (mode === active ? ' active' : '')
        + '" data-item-mode="' + mode + '">' + esc(label) + '</button>';
    }
    return tab('family', '按分类浏览') + tab('timeline', '按时间线浏览');
  }

  function bindItemModes() {
    $('main').querySelectorAll('[data-item-mode]').forEach(function (button) {
      button.addEventListener('click', function () {
        var mode = button.getAttribute('data-item-mode');
        var scope = (S.itemsNav && S.itemsNav.scope) || 'player';
        S.itemsNav = { family: null, group: null, scope: scope, itemMode: mode };
        S.page.items = { offset: 0, q: '', sort: 'id' };
        render();
      });
    });
  }

  function renderTimelineTab() {
    var scope = (S.itemsNav && S.itemsNav.scope) || 'player';
    var html = itemActionBar(scope, 'timeline') + timelineSubBar(scope)
      + '<section class="panel"><h2>全部活动时间线'
      + '<span class="spacer"></span><span class="small">点卡片直接看该活动的道具</span></h2>'
      + '<div class="tlGrid" data-tl-grid><div class="empty">载入中…</div></div></section>';
    $('main').innerHTML = html;
    bindItemModes();
    bindItemActionBar(scope);
    return paintCurrent(api('/api/view/items-timelines?scope=' + scope), function (data) {
      var grid = $('main').querySelector('[data-tl-grid]');
      if (!grid) { return; }
      if (!data.rows.length) {
        grid.innerHTML = '<div class="empty">没有可用的时间线数据</div>';
        return;
      }
      var byYear = {};
      data.rows.forEach(function (row) {
        var year = String(row.start).slice(0, 4);
        (byYear[year] = byYear[year] || []).push(row);
      });
      var html = '';
      Object.keys(byYear).sort().reverse().forEach(function (year) {
        html += '<div class="tlYearBlock"><h3>' + esc(year) + ' 年 <span class="small">'
          + byYear[year].length + ' 个活动</span></h3><div class="grid">';
        byYear[year].forEach(function (row) {
          html += '<div class="tile cat" data-tl-jump="' + esc(row.key) + '">'
            + '<div class="name">' + esc(row.label || (itemFamilyLabel(row.familyKey) + ' ' + row.activityId))
            + '</div><div class="id">' + esc(row.start) + ' → ' + esc(row.end || '')
            + '</div>' + statLine([['道具', row.itemCount]]) + '</div>';
        });
        html += '</div></div>';
      });
      grid.innerHTML = html;
      grid.querySelectorAll('[data-tl-jump]').forEach(function (tile) {
        tile.addEventListener('click', function () {
          var key = tile.getAttribute('data-tl-jump');
          var row = data.rows.filter(function (item) { return item.key === key; })[0];
          if (!row) { return; }
          S.itemsNav = { family: null, group: null, scope: scope, itemMode: 'timeline',
            timelineKey: row.key, timelineItems: row.items, timelineNames: data.names || {},
            timelineLabel: row.label || row.key };
          S.page.items = { offset: 0, q: '', sort: 'qty' };
          render();
        });
      });
    });
  }

  var ITEM_FAMILY_LABELS = {
    'general': '通用 / 系统', 'daily-tower': '每日塔', 'tower': '活动塔',
    'single-raid': '单人 Raid', 'group-battle': '集团战', 'branch': '分支活动',
    'training': '养成活动', 'witch': '魔女战', 'arena': '竞技场',
    'dungeon': '地牢活动', 'raid': 'Raid', 'accomplish': '达成活动',
    'campaign': '推广活动', 'gacha': '扭蛋活动', 'home-event': '主页活动',
    'selectable': '自选券活动'
  };

  function itemFamilyLabel(key) {
    return ITEM_FAMILY_LABELS[key] || key;
  }

  function itemLabelOf(code) {
    var table = (S.itemNames || (S.itemNames = {}));
    return table[code] || code;
  }

  var TL_STATE = { rows: [], names: {}, years: [], families: [],
    year: '', month: '', day: '', family: '', query: '', selected: null };

  function tlPad(value) { return (value < 10 ? '0' : '') + value; }

  function tlDaysInMonth(year, month) { return new Date(year, month, 0).getDate(); }

  function tlDayHasActivity(state, year, month, day) {
    if (!year || !month) { return false; }
    var stamp = year + '/' + tlPad(month) + '/' + tlPad(day);
    return state.rows.some(function (row) {
      return row.start <= stamp && (row.end || row.start) >= stamp;
    });
  }

  function openTimelinePicker(onPick) {
    var state = TL_STATE;
    state.onPick = onPick || null;
    state.query = '';
    state.selected = null;
    state.day = '';
    var host = document.createElement('div');
    host.id = 'timelineModal';
    host.className = 'modal show';
    host.innerHTML = '<div class="panel" role="dialog" aria-modal="true">'
      + '<div class="head"><strong>按时间线检索活动</strong>'
      + '<span class="small" data-tl-range></span><span class="spacer"></span>'
      + '<button class="ghost mini" data-tl-close>关闭</button></div>'
      + '<div class="tlCal">'
      + '<div class="tlDatePanel">'
      + '<div class="tlMonthNav"><button class="mini" data-tl-prev>‹</button>'
      + '<button class="mini tlMonthLabel" data-tl-ym></button>'
      + '<button class="mini" data-tl-next>›</button></div>'
      + '<button class="tlAll" data-tl-allyears>全部年份 · 全部活动</button>'
      + '<div class="tlYears" data-tl-years></div>'
      + '<button class="tlAll" data-tl-allmonths>本年全部月份</button>'
      + '<div class="tlMonths" data-tl-months></div>'
      + '<div class="tlWeek">' + ['一','二','三','四','五','六','日']     .map(function (d) { return '<span>' + d + '</span>'; }).join('') + '</div>'
      + '<div class="tlDays" data-tl-days></div>'
      + '<div class="tlPicked"><span>当前选中</span><b data-tl-picked>—</b></div>'
      + '</div>'
      + '<div class="tlLibrary">'
      + '<div class="toolbar"><input type="text" data-tl-search placeholder="搜索活动名 / 活动号 / 道具名">'
      + '<button class="mini" type="button" data-tl-search-go="1">搜索</button>'
      + '<select data-tl-family><option value="">来源：全部</option></select>'
      + '<span class="spacer"></span><span class="small" data-tl-count></span></div>'
      + '<div class="tlList" data-tl-list><div class="empty">载入中…</div></div>'
      + '</div></div></div>';
    document.body.appendChild(host);

    function close() {
      if (host.parentNode) { host.parentNode.removeChild(host); }
    }
    host.addEventListener('click', function (event) {
      if (event.target === host || event.target.closest('[data-tl-close]')) { close(); }
    });
    document.addEventListener('keydown', function handler(event) {
      if (event.key === 'Escape' && document.body.contains(host)) {
        document.removeEventListener('keydown', handler);
        close();
      }
    });

    function shiftMonth(delta) {
      var year = Number(state.year || (state.years[state.years.length - 1] || 2017));
      var month = Number(state.month || 1) + delta;
      while (month < 1) { month += 12; year -= 1; }
      while (month > 12) { month -= 12; year += 1; }
      state.year = String(year);
      state.month = String(month);
      state.day = '';
      renderCalendar();
      renderList();
    }

    function renderCalendar() {
      var rangeEl = host.querySelector('[data-tl-range]');
      if (rangeEl && state.years.length) {
        rangeEl.textContent = state.years[0] + ' — ' + state.years[state.years.length - 1];
      }
      host.querySelector('[data-tl-ym]').textContent =
        state.year ? (state.year + ' 年' + (state.month ? ' ' + state.month + ' 月' : '')) : '全部年份';
      var yearsHtml = state.years.map(function (value) {
        return '<button class="tlCell' + (String(value) === String(state.year) ? ' on' : '')
          + '" data-tl-year="' + esc(value) + '">' + esc(value) + '</button>';
      }).join('');
      host.querySelector('[data-tl-years]').innerHTML = yearsHtml;
      var monthsHtml = '';
      for (var month = 1; month <= 12; month += 1) {
        monthsHtml += '<button class="tlCell' + (String(month) === String(state.month) ? ' on' : '')
          + '" data-tl-month="' + month + '">' + month + '</button>';
      }
      host.querySelector('[data-tl-months]').innerHTML = monthsHtml;

      var daysHtml = '';
      if (state.year && state.month) {
        var year = Number(state.year), mon = Number(state.month);
        var first = new Date(year, mon - 1, 1).getDay();
        var lead = (first + 6) % 7;                       // 周一为第一列
        var total = tlDaysInMonth(year, mon);
        for (var blank = 0; blank < lead; blank += 1) { daysHtml += '<span class="tlBlank"></span>'; }
        for (var day = 1; day <= total; day += 1) {
          var has = tlDayHasActivity(state, year, mon, day);
          daysHtml += '<button class="tlDay' + (has ? ' has' : '')
            + (String(day) === String(state.day) ? ' on' : '')
            + '" data-tl-day="' + day + '">' + day + '</button>';
        }
      } else {
        daysHtml = '<span class="tlBlankWide">选择年份与月份查看日历</span>';
      }
      host.querySelector('[data-tl-days]').innerHTML = daysHtml;

      host.querySelectorAll('[data-tl-year]').forEach(function (button) {
        button.addEventListener('click', function () {
          state.year = button.getAttribute('data-tl-year');
          state.day = '';
          renderCalendar();
          renderList();
        });
      });
      host.querySelectorAll('[data-tl-month]').forEach(function (button) {
        button.addEventListener('click', function () {
          state.month = button.getAttribute('data-tl-month');
          state.day = '';
          renderCalendar();
          renderList();
        });
      });
      host.querySelectorAll('[data-tl-day]').forEach(function (button) {
        button.addEventListener('click', function () {
          state.day = button.getAttribute('data-tl-day');
          renderCalendar();
          renderList();
        });
      });
      host.querySelector('[data-tl-picked]').textContent = state.year
        ? (state.year + '/' + (state.month ? tlPad(Number(state.month)) : '')
           + (state.day ? '/' + tlPad(Number(state.day)) : ''))
        : '全部时间';
    }

    function activeRows() {
      var needle = state.query.trim().toLowerCase();
      var stamp = (state.year && state.month && state.day)
        ? (state.year + '/' + tlPad(Number(state.month)) + '/' + tlPad(Number(state.day))) : '';
      return (state.rows || []).filter(function (row) {
        if (state.family && row.familyKey !== state.family) { return false; }
        if (state.year && String(row.start).slice(0, 4) !== String(state.year)
            && String(row.end || '').slice(0, 4) !== String(state.year)) { return false; }
        if (state.year && state.month) {
          var prefix = state.year + '/' + tlPad(Number(state.month));
          if (!(String(row.start) <= prefix + '/31' && String(row.end || row.start) >= prefix + '/01')) {
            return false;
          }
        }
        if (stamp) {
          if (!(row.start <= stamp && (row.end || row.start) >= stamp)) { return false; }
        }
        if (!needle) { return true; }
        if (String(row.activityId || '').indexOf(needle) >= 0) { return true; }
        if (String(row.label || '').toLowerCase().indexOf(needle) >= 0) { return true; }
        return (row.items || []).some(function (code) {
          return code.toLowerCase().indexOf(needle) >= 0
            || String(state.names[code] || '').toLowerCase().indexOf(needle) >= 0;
        });
      });
    }

    function renderList() {
      var rows = activeRows();
      var countEl = host.querySelector('[data-tl-count]');
      if (countEl) {
        countEl.textContent = rows.length + ' 个活动 · 共 '
          + rows.reduce(function (sum, row) { return sum + row.itemCount; }, 0) + ' 种道具';
      }
      var list = host.querySelector('[data-tl-list]');
      if (!rows.length) {
        list.innerHTML = '<div class="empty">这个时间范围没有对应活动</div>';
        return;
      }
      var html = '';
      rows.forEach(function (row) {
        var label = row.label || (itemFamilyLabel(row.familyKey) + ' ' + row.activityId);
        html += '<button class="tlRow' + (state.selected === row.key ? ' active' : '')
          + '" data-tl-row="' + esc(row.key) + '">'
          + '<span class="tlHead"><b>' + esc(label) + '</b>'
          + '<span class="tlGo">' + (state.onPick ? '选择' : '查看') + '</span></span>'
          + '<span class="tlMeta"><span class="tlDate">' + esc(row.start)
          + (row.end && row.end !== row.start ? ' → ' + esc(row.end) : '') + '</span>'
          + '<span>' + esc(itemFamilyLabel(row.familyKey))
          + (row.activityId ? ' · #' + esc(row.activityId) : '')
          + ' · ' + row.itemCount + ' 种道具'
          + (row.shops.length ? ' · 商店 ' + row.shops.length : '')
          + '</span></span></button>';
      });
      list.innerHTML = html;
      list.querySelectorAll('[data-tl-row]').forEach(function (button) {
        button.addEventListener('click', function () {
          var key = button.getAttribute('data-tl-row');
          state.selected = key;
          var row = (state.rows || []).filter(function (item) { return item.key === key; })[0];
          if (state.onPick && row) {
            close();
            state.onPick(row, state.names);
            return;
          }
          renderList();
          showDetail(key);
        });
      });
    }

    function showDetail(key) {
      var row = (state.rows || []).filter(function (item) { return item.key === key; })[0];
      if (!row) { return; }
      var label = row.label || (itemFamilyLabel(row.familyKey) + ' ' + row.activityId);
      var html = '<div class="tlDetail"><div class="tlDetailHead"><b>' + esc(label) + '</b>'
        + '<span class="small">' + esc(row.start) + ' → ' + esc(row.end || '')
        + ' · ' + row.items.length + ' 种道具</span></div><div class="grid">';
      row.items.forEach(function (code) {
        html += '<div class="tile">'
          + thumb('/assets/items/' + code.toLowerCase() + '.png', code, 'icon')
          + '<div class="name">' + esc(state.names[code] || code) + '</div>'
          + '<div class="id">' + esc(code) + '</div></div>';
      });
      html += '</div>';
      if (row.shops.length) {
        html += '<div class="small">相关商店 ID：' + esc(row.shops.join(', ')) + '</div>';
      }
      html += '<div class="toolbar"><button class="mini" data-tl-back>返回列表</button></div></div>';
      var list = host.querySelector('[data-tl-list]');
      list.innerHTML = html;
      list.querySelector('[data-tl-back]').addEventListener('click', function () {
        state.selected = null;
        renderList();
      });
    }

    host.querySelector('[data-tl-prev]').addEventListener('click', function () { shiftMonth(-1); });
    host.querySelector('[data-tl-next]').addEventListener('click', function () { shiftMonth(1); });
    host.querySelector('[data-tl-allyears]').addEventListener('click', function () {
      state.year = ''; state.month = ''; state.day = '';
      renderCalendar();
      renderList();
    });
    host.querySelector('[data-tl-allmonths]').addEventListener('click', function () {
      state.month = ''; state.day = '';
      renderCalendar();
      renderList();
    });
    var search = host.querySelector('[data-tl-search]');
    search.addEventListener('input', function () {
      state.query = search.value;
      renderList();
    });
    // 移动端提交按钮：确认当前输入并收起软键盘
    var searchGo = host.querySelector('[data-tl-search-go]');
    if (searchGo) {
      searchGo.addEventListener('click', function () {
        state.query = search.value;
        renderList();
        if (search.blur) { search.blur(); }
      });
    }
    var familySelect = host.querySelector('[data-tl-family]');
    familySelect.addEventListener('change', function () {
      state.family = familySelect.value;
      renderList();
    });

    api('/api/view/items-timelines?scope=all').then(function (data) {
      state.rows = data.rows || [];
      state.names = data.names || {};
      state.years = data.years || [];
      state.families = data.families || [];
      (data.families || []).forEach(function (value) {
        var option = document.createElement('option');
        option.value = value;
        option.textContent = itemFamilyLabel(value);
        familySelect.appendChild(option);
      });
      if (!state.year && state.years.length) {
        state.year = state.years[state.years.length - 1];
        state.month = '';
      }
      renderCalendar();
      renderList();
    }).catch(function (error) {
      host.querySelector('[data-tl-list]').innerHTML =
        '<div class="empty">加载失败：' + esc(error.message) + '</div>';
    });
  }

  // 从 URL 直接进入某个活动时，按 key 取回该活动的道具清单
  function hydrateTimelineItem(nav) {
    var scope = nav.scope || 'player';
    return paintCurrent(api('/api/view/items-timelines?scope=' + scope), function (data) {
      var row = (data.rows || []).filter(function (item) { return item.key === nav.timelineKey; })[0];
      if (!row) {
        $('main').innerHTML = '<div class="empty">这个时间线没有可显示的道具</div>';
        return;
      }
      S.itemsNav = { family: null, group: null, scope: scope, itemMode: 'timeline',
        timelineKey: row.key, timelineItems: row.items, timelineNames: data.names || {},
        timelineLabel: row.label || row.key };
      render();
    });
  }

  function renderTimelineItems() {
    var nav = S.itemsNav || {};
    if (!nav.timelineItems && nav.timelineKey) { return hydrateTimelineItem(nav); }
    var codes = nav.timelineItems || [];
    var page = pageOf('items');
    var scope = nav.scope || 'player';
    var limit = 200;
    var url = '/api/view/items?scope=' + scope
      + '&codes=' + encodeURIComponent(codes.join(','))
      + '&q=' + encodeURIComponent(page.q || '')
      + '&offset=0&limit=500&sort=' + (page.sort || 'id');
    return paintCurrent(api(url), function (data) {
      var rows = data.rows || [];
      var html = itemActionBar(scope, 'timeline') + timelineSubBar(scope)
        + '<div class="toolbar"><span class="small">' + esc(nav.timelineLabel || nav.timelineKey) + '</span>'
        + '<input type="text" data-tl-filter placeholder="筛选这个活动的道具" value="'
        + esc(page.q || '') + '">'
        + '<button class="mini" type="button" data-tl-filter-go="1">搜索</button>'
        + '<select data-sort><option value="qty">按数量</option><option value="name">按名称</option>'
        + '<option value="id">按 ID</option></select>'
        + '<span class="spacer"></span><span class="small">' + rows.length + ' 种道具</span></div>';
      if (!rows.length) {
        html += '<div class="empty">这个活动下没有匹配的道具</div>';
      } else {
        html += '<div class="grid">';
        rows.forEach(function (row) {
          html += itemTileWithSource(row);
        });
        html += '</div>';
      }
      $('main').innerHTML = html;
      bindCrumb();
      bindItemActionBar(scope, scope);
      var filter = $('main').querySelector('[data-tl-filter]');
      if (filter) {
        function applyTimelineFilter() {
          S.page.items = { offset: 0, q: filter.value, sort: 'id' };
          render();
        }
        filter.addEventListener('keydown', function (event) {
          if (event.key !== 'Enter') { return; }
          event.preventDefault();
          applyTimelineFilter();
        });
        var filterGo = $('main').querySelector('[data-tl-filter-go]');
        if (filterGo) {
          filterGo.addEventListener('click', function () {
            applyTimelineFilter();
            if (filter.blur) { filter.blur(); }
          });
        }
      }
      $('main').querySelectorAll('[data-res-arena-save]').forEach(function (button) {
        button.addEventListener('click', function () {
          var field = button.getAttribute('data-res-arena-save');
          var input = $('main').querySelector('[data-res-arena-field="' + field + '"]');
          var value = readRequiredInteger(input, 0);
          if (value === null) { return; }
          var op = { op: 'arena.set' };
          op[field] = value;
          edit([op]);
        });
      });
      var sortSelect = $('main').querySelector('[data-sort]');
      if (sortSelect) {
        sortSelect.value = page.sort || 'id';
        sortSelect.addEventListener('change', function () {
          S.page.items = { offset: 0, q: page.q || '', sort: sortSelect.value };
          render();
        });
      }
      bindQtyInputs(rows);
    });
  }

  // 数量输入框 + 应用按钮（分类页与时间线页共用）
  function bindQtyInputs(rows) {
    $('main').querySelectorAll('[data-save]').forEach(function (button, index) {
      button.addEventListener('click', function () {
        var tile = button.closest('.tile');
        var input = tile.querySelector('[data-qty]');
        var value = readRequiredInteger(input);
        if (value === null) { return; }
        edit([{ op: 'item.set', itemId: rows[index].itemId, quantity: value }]);
      });
    });
  }

  var PERMANENT_FAMILIES = { 'general': 1 };

  // 来源：有时间线就给活动名 + 起止；没有时间线但属于活动分类，标「活动」而不是「常驻」
  function itemSourceText(row) {
    var tl = row.timeline;
    if (tl && tl.start) {
      var span = tl.start + (tl.end && tl.end !== tl.start ? ' ~ ' + tl.end : '');
      return (tl.label || row.groupLabel || '活动') + '　' + span;
    }
    if (PERMANENT_FAMILIES[row.familyKey] || !row.activityId) {
      return '常驻　' + (row.groupLabel || '通用道具');
    }
    return (row.groupLabel || '活动道具') + '　（该期时间未收录）';
  }

  function itemIsPermanent(row) {
    return !!(PERMANENT_FAMILIES[row.familyKey] || !row.activityId);
  }

  function itemTileWithSource(row) {
    var tip = esc(itemSourceText(row));
    var html = '<div class="tile hasTip" title="' + tip + '">'
      + thumb(row.icon, row.name, 'icon')
      + '<div class="name">' + esc(row.name) + '</div>'
      + '<div class="id">' + esc(row.itemId) + (row.type ? ' · ' + esc(row.type) : '') + '</div>'
      + '<div class="tags">'
      + (row.owned ? '<span class="tag ok">已拥有</span>' : '<span class="tag">未拥有</span>')
      + '<span class="tag src">' + (itemIsPermanent(row) ? '常驻'
        : (row.timeline && row.timeline.start ? '限时活动' : '活动道具')) + '</span>'
      + '</div>'
      // 真实值由下面的 statLine 显示，这里只放写入框
      + '<div class="row"><input data-qty type="number" min="0" placeholder="新值" value="">'
      + '<button class="mini" data-save>应用</button></div>'
      + statLine([['持有', row.quantity], ['累计', row.total]])
      + '</div>';
    return html;
  }

  // 一级：按分类浏览（16 个来源类型）
  function renderItemFamilies() {
    var scope = (S.itemsNav && S.itemsNav.scope) || 'player';
    return paintCurrent(api('/api/view/items-families?scope=' + scope), function (data) {
      var html = itemActionBar(scope, 'family')
        + '<div class="toolbar">' + itemCrumb()
        + '<input type="text" data-global-search placeholder="全局搜索道具（名称 / itemId）">'
        + '<button class="mini" type="button" data-global-search-go="1">搜索</button>'
        + '<select data-scope><option value="player">玩家可见道具</option>'
        + '<option value="all">全部（含内部道具）</option></select>'
        + '<span class="spacer"></span>'
        + '<span class="small">' + data.totalItems + ' 种道具，按来源活动分 ' + data.families.length
        + ' 类</span></div><div class="grid wide">';
      data.families.forEach(function (family) {
        html += '<div class="tile cat" data-family="' + esc(family.key) + '">'
          + '<div class="name">' + esc(family.label) + '</div>'
          + '<div class="id">' + family.itemCount + ' 种 · ' + family.groupCount + ' 组活动</div>'
          + statLine([['已拥有', family.owned]])
          + '</div>';
      });
      html += '</div>';
      $('main').innerHTML = html;
      bindCrumb();
      bindItemActionBar(scope);
      var scopeSelect = $('main').querySelector('[data-scope]');
      if (scopeSelect) {
        scopeSelect.value = scope;
        scopeSelect.addEventListener('change', function () {
          S.itemsNav = { family: null, group: null, scope: scopeSelect.value };
          S.page.items = { offset: 0, q: '', sort: 'id' };
          render();
        });
      }
      var globalSearch = $('main').querySelector('[data-global-search]');
      if (globalSearch) {
        // 回车和按钮共用同一个提交动作；移动端软键盘不保证有回车键。
        function runGlobalSearch() {
          var term = globalSearch.value.trim();
          if (!term) { return; }
          S.itemsNav = { family: null, group: null, scope: scope, search: term };
          S.page.items = { offset: 0, q: term, sort: 'id' };
          render();
        }
        globalSearch.addEventListener('keydown', function (event) {
          if (event.key !== 'Enter') { return; }
          event.preventDefault();
          runGlobalSearch();
        });
        var globalGo = $('main').querySelector('[data-global-search-go]');
        if (globalGo) {
          globalGo.addEventListener('click', function () {
            runGlobalSearch();
            if (globalSearch.blur) { globalSearch.blur(); }
          });
        }
      }
      $('main').querySelectorAll('[data-family]').forEach(function (tile) {
        tile.addEventListener('click', function () {
          var key = tile.getAttribute('data-family');
          var picked = data.families.filter(function (item) { return item.key === key; })[0] || {};
          S.itemsNav = { family: key, familyLabel: picked.label, group: null, scope: scope };
          S.page.items = { offset: 0, q: '', sort: 'id' };
          render();
        });
      });
    });
  }

  // 二级：某个分类下的活动组
  function renderItemGroups(family) {
    var nav = S.itemsNav || {};
    var scope = nav.scope || 'player';
    return paintCurrent(api('/api/view/items-groups?family=' + encodeURIComponent(family)
      + '&scope=' + scope), function (data) {
      var html = itemActionBar(scope, 'family')
        + '<div class="toolbar">' + itemCrumb()
        + '<input type="text" data-filter placeholder="过滤活动名">'
        + '<button class="mini" type="button" data-filter-go="1">搜索</button>'
        + '<span class="spacer"></span><span class="small">' + data.total + ' 组活动</span></div>'
        + '<div class="grid wide">';
      (data.groups || []).forEach(function (group) {
        html += '<div class="tile cat" data-group="' + esc(group.key) + '">'
          + '<div class="name">' + esc(group.label) + '</div>'
          + '<div class="id">' + group.count + ' 种道具</div>'
          + statLine([['已拥有', group.owned]])
          + '</div>';
      });
      html += '</div>';
      $('main').innerHTML = html;
      bindCrumb();
      bindItemActionBar(scope);
      var filter = $('main').querySelector('[data-filter]');
      if (filter) {
        // 这个框原先是「只认回车」的即时过滤，移动端没有回车键就用不了。
        // 抽成 applyFilter，回车和按钮共用。
        function applyFilter() {
          var term = (filter.value || '').trim().toLowerCase();
          $('main').querySelectorAll('[data-group]').forEach(function (tile) {
            var name = tile.querySelector('.name').textContent.toLowerCase();
            tile.style.display = (!term || name.indexOf(term) >= 0) ? '' : 'none';
          });
        }
        filter.addEventListener('keydown', function (event) {
          if (event.key !== 'Enter') { return; }
          event.preventDefault();
          applyFilter();
        });
        var filterGo = $('main').querySelector('[data-filter-go]');
        if (filterGo) {
          filterGo.addEventListener('click', function () {
            applyFilter();
            if (filter.blur) { filter.blur(); }
          });
        }
      }
      $('main').querySelectorAll('[data-group]').forEach(function (tile) {
        tile.addEventListener('click', function () {
          var key = tile.getAttribute('data-group');
          var picked = (data.groups || []).filter(function (item) { return item.key === key; })[0] || {};
          S.itemsNav = { family: family, familyLabel: nav.familyLabel, group: key,
            groupLabel: picked.label, scope: scope };
          S.page.items = { offset: 0, q: '', sort: 'id' };
          render();
        });
      });
    });
  }

  function renderItemList(group) {
    var tabId = 'items';
    var page = pageOf(tabId);
    var limit = 200;
    var sort = page.sort || 'id';
    var searching = !group && S.itemsNav && S.itemsNav.search;
    var url = '/api/view/items?scope=' + ((S.itemsNav && S.itemsNav.scope) || 'player')
      + (group ? '&group=' + encodeURIComponent(group) : '')
      + '&offset=' + page.offset
      + '&limit=' + limit + '&sort=' + sort + '&q=' + encodeURIComponent(page.q || '');
    return paintCurrent(api(url), function (data) {
      var owned = data.rows.filter(function (row) { return row.owned; }).length;
      var html = itemActionBar((S.itemsNav && S.itemsNav.scope) || 'player', 'family')
      + '<div class="toolbar">' + itemCrumb()
        + (searching ? '<span class="small">搜索「' + esc(S.itemsNav.search) + '」</span>'
          + '<button class="mini" data-search-clear>返回分类</button>' : '')
        + '<input type="text" data-search placeholder="搜索道具名称或 itemId">'
        + '<select data-sort><option value="qty">按数量</option><option value="name">按名称</option>'
        + '<option value="id">按 ID</option></select><span class="spacer"></span>'
        + '<span class="small">' + (searching ? '匹配 ' : '本组 ') + data.total
        + ' 种（本页已有 ' + owned + ' 种）</span></div>';
      html += '<div class="grid">';
      data.rows.forEach(function (row) {
        html += itemTileWithSource(row);
      });
      html += '</div>' + pagerHtml(data.total, limit, page);
      $('main').innerHTML = html;
      bindCrumb();
      bindItemActionBar((S.itemsNav && S.itemsNav.scope) || 'player');
      searchBox(tabId, '搜索道具', render);
      bindPager(tabId, limit, render);
      var clearSearch = $('main').querySelector('[data-search-clear]');
      if (clearSearch) {
        clearSearch.addEventListener('click', function () {
          S.itemsNav = { family: null, group: null,
            scope: (S.itemsNav && S.itemsNav.scope) || 'player' };
          S.page.items = { offset: 0, q: '', sort: 'id' };
          render();
        });
      }
      var sortSelect = $('main').querySelector('[data-sort]');
      sortSelect.value = sort;
      sortSelect.addEventListener('change', function () {
        page.sort = sortSelect.value;
        page.offset = 0;
        render();
      });
      bindQtyInputs(data.rows);
    });
  }

  function openItemPicker() {
    openPicker({
      title: '添加道具',
      placeholder: '搜索道具名称或 itemId（留空列出常用条目）',
      load: function (q) { return api('/api/catalog/items?limit=120&q=' + encodeURIComponent(q)); },
      meta: function (data) { return '匹配 ' + data.total + ' 条，按名称选择后填数量'; },
      render: function (rows) {
        var html = '<div class="grid">';
        rows.forEach(function (row) {
          html += tileHtml(
            thumb('/assets/items/' + String(row.itemId).toLowerCase() + '.png', row.name, 'icon'),
            row.name,
            row.itemId + (row.unit ? ' · ' + row.unit : ''),
            '<div class="row"><input data-qty type="number" min="0" value="1">'
              + '<button class="mini" data-add>添加</button></div>'
          );
        });
        return html + '</div>';
      },
      bind: function (host, rows) {
        host.querySelectorAll('[data-add]').forEach(function (button, index) {
          button.addEventListener('click', function (event) {
            var input = button.closest('.tile').querySelector('[data-qty]');
            var value = readRequiredInteger(input);
            if (value === null) { event.preventDefault(); return; }
            edit([{ op: 'item.add', itemId: rows[index].itemId, quantity: value }]);
          });
        });
      }
    });
  }

  // ------------------------------------------------------------ 角色与卡片

  function openCharaPicker() {
    openPicker({
      title: '添加魔法少女',
      placeholder: '搜索已实装角色的名称或编号',
      pageSize: 120,
      load: function (q, offset, limit) {
        return api('/api/view/chara-catalog?limit=' + limit + '&offset=' + offset + '&q=' + encodeURIComponent(q));
      },
      meta: function (data) { return '匹配 ' + data.total + ' 名'; },
      render: function (rows) {
        var html = '<div class="grid wide">';
        rows.forEach(function (row) {
          html += '<div class="tile">' + thumb(row.face || row.icon, row.name, 'faceAvatar')
            + '<div class="name">' + esc(row.name) + '</div>'
            + '<div class="id">#' + esc(row.charaId) + ' · 初始 ' + esc(row.defaultCard ? row.defaultCard.rank : '无卡')
            + '</div>'
            + '<div class="tags"><span class="tag">' + esc(row.attributeLabel) + '</span>'
            + (row.owned ? '<span class="tag ok">已拥有</span>' : '<span class="tag">未拥有</span>') + '</div>'
            + (row.addable
              ? '<div class="row"><input data-lv type="number" min="1" value="1" style="width:70px">'
                + '<button class="mini" data-add-chara="' + esc(row.charaId) + '">获取</button></div>'
              : '<div class="row"><span class="small">' + (row.owned ? '已持有该角色' : '缺少卡片数据') + '</span></div>')
            + '</div>';
        });
        return html + '</div>';
      },
      bind: function (host, rows) {
        host.querySelectorAll('[data-add-chara]').forEach(function (button) {
          button.addEventListener('click', function (event) {
            var tile = button.closest('.tile');
            var level = readInteger(tile.querySelector('[data-lv]'));
            if (level === null) { event.preventDefault(); return; }
            edit([{ op: 'chara.add', charaId: Number(button.getAttribute('data-add-chara')), level: level }]);
          });
        });
      }
    });
  }

  function renderCharas() {
    if (S.charaSel) { return renderCharaDetail(); }
    var tabId = 'charas';
    var page = pageOf(tabId);
    var limit = 120;
    var url = '/api/view/charas?offset=' + page.offset + '&limit=' + limit + '&q=' + encodeURIComponent(page.q || '');
    return paintCurrent(api(url), function (data) {
      var html = '<div class="toolbar"><input type="text" data-search placeholder="搜索角色名称或卡片名">'
        + '<button data-add-chara>添加魔法少女…</button>'
        + '<span class="spacer"></span><span class="small">共 ' + data.total
        + ' 名魔法少女（点击卡片进入详细编辑）</span></div><div class="grid wide">';
      data.rows.forEach(function (row) {
        html += '<div class="tile cat" data-chara="' + esc(row.userCardId) + '">'
          + thumb(row.face || row.icon, row.name, 'faceAvatar')
          + '<div class="name">' + esc(row.name) + '</div>'
          + '<div class="id">' + esc(row.cardName) + '</div>'
          + '<div class="tags"><span class="tag">' + esc(row.attributeLabel) + '</span>'
          + '<span class="tag">' + esc(row.cardRank || '') + '</span>'
          + '<span class="tag ok">Lv ' + esc(row.level) + '</span></div>'
          + statLine([['Magia', row.magiaLevel], ['命运宝石', row.lbItemNum]])
          + '</div>';
      });
      html += '</div>' + pagerHtml(data.total, limit, page);
      $('main').innerHTML = html;
      searchBox(tabId, '搜索角色', render);
      bindPager(tabId, limit, render);
      $('main').querySelector('[data-add-chara]').addEventListener('click', openCharaPicker);
      $('main').querySelectorAll('[data-chara]').forEach(function (tile) {
        tile.addEventListener('click', function () {
          S.charaSel = tile.getAttribute('data-chara');
          render();
        });
      });
    });
  }

  function charaRow(label, value, spec, options) {
    var html = '<div class="fieldRow" data-spec="' + esc(JSON.stringify(spec || {})) + '">';
    html += '<label>' + esc(label) + '</label>';
    if (options) {
      html += '<select data-field>';
      options.forEach(function (item) {
        var selected = String(item[0]) === String(value) ? ' selected' : '';
        html += '<option value="' + esc(item[0]) + '"' + selected + '>' + esc(item[1]) + '</option>';
      });
      html += '</select>';
    } else if (typeof value === 'boolean') {
      html += '<select data-field><option value="1"' + (value ? ' selected' : '') + '>是</option>'
        + '<option value="0"' + (value ? '' : ' selected') + '>否</option></select>';
    } else {
      var shown = (value === null || value === undefined) ? '' : value;
      // 当前值只读，写入框留空
      html += '<span class="small" data-real>' + (shown === '' ? '（空）' : esc(shown)) + '</span>'
        + '<input data-field type="text" placeholder="新值" value="">';
    }
    html += '<button class="mini" data-apply>应用</button></div>';
    return html;
  }


  function charaPanelList() {
    return [
      { key: 'level', label: '等级与经验', desc: '升级 / 降级，数值按公式重算' },
      { key: 'magia', label: '魔力（Magia）', desc: 'Magia 等级 1-5' },
      { key: 'revision', label: '魔力解放', desc: '已解放次数与命运宝石（每次 +1 结晶槽位）' },
      { key: 'episode', label: '剧情 Episode', desc: '羁绊点与 Episode 等级' },
      { key: 'spirit', label: '精神强化', desc: 'Spirit 树（含情感技能）开启 / 关闭' },
      { key: 'attribute', label: '属性强化', desc: '对同属性全体角色生效的 HP / 攻 / 防' },
      { key: 'awake', label: '觉醒（升星）', desc: '升星链、素材与觉醒费用' },
      { key: 'story', label: '剧情（角色 / 衣装）', desc: '角色剧情与衣装剧情的通关状态' },
      { key: 'costume', label: '衣装', desc: '衣装获取状态与当前穿着' },
      { key: 'skin', label: '外观', desc: '卡面、Live2D、启用状态' },
      { key: 'rank', label: '星级切换', desc: '换成同角色的任意星级卡' }
    ];
  }

  function charaHeader(d, card) {
    return '<section class="panel charaHead">' + thumb(d.face || d.icon, d.name, 'charaFace')
      + '<div><h2>' + esc(d.name) + ' <span class="small">' + esc(d.kana || '') + '</span></h2>'
      + '<p class="small">' + esc(d.attributeLabel) + ' · ' + esc(d.school || '') + ' · '
      + esc(card.cardName || '') + ' #' + esc(card.cardId || '') + '</p>'
      + '<div class="tags"><span class="tag">' + esc(card.rank || '') + '</span>'
      + '<span class="tag ok">Lv ' + esc(card.level) + ' / ' + esc(card.maxLevel || '?') + '</span>'
      + '<span class="tag">Magia ' + esc(card.magiaLevel) + '</span>'
      + '<span class="tag">Episode ' + esc(d.episode.level) + ' / 5</span>'
      + '<span class="tag">命运宝石 ' + esc(d.chara.lbItemNum || 0) + '</span></div>'
      + charaDeleteHtml(d) + '</section>';
  }

  // 环彩羽（1001）是剧情起点，任何存档都必须保留，按钮禁用并说明原因。
  var PROTECTED_CHARA_IDS = { 1001: 1 };

  function charaDeleteHtml(d) {
    if (PROTECTED_CHARA_IDS[Number(d.charaId)]) {
      return '<div class="row"><button class="mini" disabled title="环彩羽是剧情起点角色，不允许删除">'
        + '删除此少女</button><span class="small">环彩羽是剧情起点角色，不允许删除。</span></div>';
    }
    return '<div class="row"><button class="mini danger" data-chara-delete="' + esc(d.userCardId)
      + '">删除此少女</button><span class="small">连同卡面、精神树、属性强化、衣装与队伍引用一起移除，'
      + '总战力扣掉这张卡的白板；可用「撤销」回滚。</span></div>';
  }

  function charaPanelHtml(panel, d, card) {
    if (panel === 'level') {
      return '<section class="panel"><h2>等级与经验 <span class="tag ok">可回退</span></h2>'
        + charaRow('等级（上限 ' + esc(card.maxLevel || '?') + '）', card.level,
          { op: 'card.set', id: d.userCardId, field: 'level' })
        + charaRow('经验（本级需要 ' + esc(card.experienceCap || 0) + '）', card.experience,
          { op: 'card.set', id: d.userCardId, field: 'experience' })
        + '<p class="small">改等级后 HP / 攻击 / 防御按游戏公式重算，经验清零。</p></section>';
    }
if (panel === 'magia') {
      var dop = d.doppel || {};
      var html = '<section class="panel"><h2>魔力（Magia） <span class="tag ok">可回退</span></h2>'
        + charaRow('Magia 等级', card.magiaLevel,
          { op: 'card.set', id: d.userCardId, field: 'magiaLevel' },
          [[1, '1'], [2, '2'], [3, '3'], [4, '4'], [5, '5']])
        + '<p class="small">游戏内需要素材与 Episode 等级；编辑器允许直接调整与回退。</p>';
      if (dop.doppelId) {
        html += '<h3 class="sub">魔女化身（Doppel）</h3><div class="kvList">'
          + '<div class="kv"><span>名称</span><strong>' + esc(dop.name || ('Doppel ' + dop.doppelId)) + '</strong></div>'
          + '<div class="kv"><span>称号</span><strong>' + esc(dop.title || '—') + '</strong></div>'
          + '<div class="kv"><span>Doppel ID</span><strong>' + esc(dop.doppelId) + '</strong></div>'
          + '<div class="kv"><span>状态</span><strong>' + (dop.unlocked ? '已解锁' : '未解锁') + '</strong></div>'
          + '</div><div class="row">'
          + (dop.unlocked
            ? '<button class="mini" data-doppel-set="0">取消解锁</button>'
            : '<button class="mini" data-doppel-set="1">解锁魔女化身</button>')
          + '<span class="small">游戏内要 Magia Lv5 并通关对应剧情；这里直接改存档里的 userDoppelList，'
          + '不改卡片、不改素材。</span></div>';
        if (dop.description) {
          html += '<details class="note"><summary class="small">简介</summary>'
            + '<p class="small pieceDesc">' + esc(nl(dop.description)) + '</p></details>';
        }
      } else {
        html += '<p class="small">官方 master 里没有这个角色的魔女化身。</p>';
      }
      return html + '</section>';
    }
    if (panel === 'revision') {
      var cap = 1 + (card.revision || 0);
      return '<section class="panel"><h2>魔力解放（revision） <span class="tag ok">可回退</span></h2>'
        + charaRow('已解放次数（revision）', card.revision,
          { op: 'card.set', id: d.userCardId, field: 'revision' },
          [[0, '0'], [1, '1'], [2, '2'], [3, '3']])
        + charaRow('命运宝石（lbItemNum）', d.chara.lbItemNum,
          { op: 'chara.set', userCardId: d.userCardId, field: 'lbItemNum' })
        + '<p class="small">每次魔力解放消耗命运宝石，记忆结晶槽位 = 1 + 已解放次数，最多 4 位'
        + '（当前 ' + esc(Math.min(4, cap)) + ' 位）。图标：' + thumb(d.gemIcon, '命运宝石', 'gemIcon') + '</p></section>';
    }
    if (panel === 'episode') {
      return '<section class="panel"><h2>剧情（Episode） <span class="tag ok">可回退</span></h2>'
        + charaRow('羁绊点（bondsTotalPt）', d.chara.bondsTotalPt,
          { op: 'chara.set', userCardId: d.userCardId, field: 'bondsTotalPt' })
        + '<p class="small">当前 Episode ' + esc(d.episode.level) + ' / 5'
        + (d.episode.next ? '，下一级需要 ' + esc(d.episode.next) + ' 羁绊点' : '，已满级')
        + '；阈值 ' + esc((d.episode.thresholds || []).join(' / ')) + '</p></section>';
    }

    if (panel === 'skin') {
      return '<section class="panel"><h2>外观</h2>'
        + charaRow('显示卡面 ID', card.displayCardId,
          { op: 'card.set', id: d.userCardId, field: 'displayCardId' })
        + charaRow('Live2D 服装 ID', d.chara.live2dId,
          { op: 'chara.set', userCardId: d.userCardId, field: 'live2dId' })
        + charaRow('启用中', !!card.enabled, { op: 'card.set', id: d.userCardId, field: 'enabled' })
        + '</section>';
    }
    if (panel === 'rank') {
      var html = '<section class="panel"><h2>星级切换（升星降星都允许）</h2>'
        + '<table><thead><tr><th>星级</th><th>卡片</th><th>操作</th></tr></thead><tbody>';
      (d.siblings || []).forEach(function (row) {
        var current = String(row.cardId) === String(card.cardId);
        html += '<tr><td>' + esc(row.rank) + '</td><td>' + esc(row.name) + ' <span class="small">#'
          + esc(row.cardId) + '</span></td><td>'
          + (current ? '<span class="tag ok">当前使用</span>'
            : '<button class="mini" data-swap-card="' + esc(row.cardId) + '">换成这张卡</button>')
          + '</td></tr>';
      });
      return html + '</tbody></table></section>';
    }
    if (panel === 'spirit') { return spiritPanelHtml(d); }
    if (panel === 'attribute') { return attributePanelHtml(d); }
    if (panel === 'awake') { return awakePanelHtml(d); }
    if (panel === 'story') { return storyPanelHtml(d); }
    if (panel === 'costume') { return costumePanelHtml(d); }
    return '';
  }

// ------------------------------------------------------------ 精神强化（SVG 树）

  // 节点贴图取自 APK 内 image_web/page/chara/tree/icon_*.png（70×70，游戏原图）。
  var SPIRIT_ICON = {
    HP: 'icon_hp.png', ATTACK: 'icon_atk.png', DEFENSE: 'icon_def.png',
    DISK_ACCELE: 'icon_accele.png', DISK_BLAST: 'icon_blast.png', DISK_CHARGE: 'icon_charge.png'
  };
  var SPIRIT_FIELD_NAME = { HP: 'HP', ATTACK: '攻击', DEFENSE: '防御', DISK_ACCELE: 'Accele 加成',
    DISK_BLAST: 'Blast 加成', DISK_CHARGE: 'Charge 加成' };

  function spiritIcon(node) {
    if (node.skill) {
      return '/assets/spirit/' + (node.skill.type === 'ABILITY' ? 'icon_ability.png' : 'icon_skill.png');
    }
    var file = SPIRIT_ICON[node.type];
    return file ? '/assets/spirit/' + file : '';
  }

  function spiritCapLabel(node) {
    if (!node) { return ''; }
    if (node.type === 'START') { return '起点'; }
    if (node.skill) { return node.skill.type === 'ABILITY' ? '能力' : '技能'; }
    return '+' + (node.value || 0);
  }

  function spiritLabel(node) {
    if (!node) { return ''; }
    if (node.type === 'START') { return '起点'; }
    if (node.skill) { return node.skill.name || ('情感技能 ' + node.skill.id); }
    return (SPIRIT_FIELD_NAME[node.type] || node.type) + ' +' + (node.value || 0);
  }

  function spiritTreeSvg(spirit, selectedId) {
    var nodes = spirit.nodes || [];
    var byId = {};
    nodes.forEach(function (node) { byId[String(node.cellId)] = node; });
    var b = spirit.bounds || { minX: 0, maxX: 4096, minY: 0, maxY: 4096 };
    var pad = 170;
    var w = Math.max(b.maxX - b.minX, 1) + pad * 2;
    var h = Math.max(b.maxY - b.minY, 1) + pad * 2;
    var svg = '<svg class="spiritTree" viewBox="' + (b.minX - pad) + ' ' + (b.minY - pad) + ' ' + w + ' ' + h
      + '" preserveAspectRatio="xMidYMid meet"><g>';
    var seen = {};
    nodes.forEach(function (node) {
      (node.links || []).forEach(function (childId) {
        var child = byId[String(childId)];
        if (!child) { return; }
        var key = Math.min(node.cellId, childId) + ':' + Math.max(node.cellId, childId);
        if (seen[key]) { return; }
        seen[key] = true;
        svg += '<line class="spiritLink' + (node.opened && child.opened ? ' on' : '') + '" x1="' + node.x
          + '" y1="' + node.y + '" x2="' + child.x + '" y2="' + child.y + '"/>';
      });
    });
    nodes.forEach(function (node) {
      var cls = 'spiritNode type-' + String(node.type || '').toLowerCase().replace(/_/g, '-');
      if (node.opened) { cls += ' opened'; }
      if (node.canOpen) { cls += ' can'; }
      if (String(node.cellId) === String(selectedId)) { cls += ' sel'; }
      var icon = spiritIcon(node);
      svg += '<g class="' + cls + '" data-spirit-node="' + esc(node.cellId) + '" transform="translate(' + node.x
        + ',' + node.y + ')"><circle r="48"/>' + (icon
          ? '<image href="' + icon + '" xlink:href="' + icon
            + '" x="-35" y="-35" width="70" height="70" preserveAspectRatio="xMidYMid meet"/>'
          : '<text class="glyph" y="18">★</text>')
        + '<text class="cap" y="92">' + esc(spiritCapLabel(node)) + '</text></g>';
    });
    return svg + '</g></svg>';
  }

  function spiritSideHtml(node, spirit) {
    if (!node) { return '<div class="spiritSide"><p class="small">点击左侧节点查看详情。</p></div>'; }
    var html = '<div class="spiritSide"><h3>' + esc(spiritLabel(node)) + '</h3><div class="kvList">'
      + '<div class="kv"><span>节点 ID</span><strong>' + esc(node.cellId) + '</strong></div>'
      + '<div class="kv"><span>类型</span><strong>' + esc(node.type) + '</strong></div>';
    if (node.field) {
      html += '<div class="kv"><span>加成</span><strong>+' + esc(node.value) + ' ' + esc(node.field) + '</strong></div>';
    }
    html += '<div class="kv"><span>前置</span><strong>' + esc(node.need || '无') + '</strong></div>';
    if (node.skill) {
      html += '<div class="kv"><span>情感技能</span><strong>' + esc(node.skill.name || '') + '</strong></div>'
        + '<div class="kv"><span>说明</span><strong>' + esc(node.skill.description || '') + '</strong></div>';
    }
    html += '<div class="kv"><span>状态</span><strong>' + (node.opened ? '已开启' : (node.canOpen ? '可开启' : '锁定'))
      + '</strong></div></div>';
    if (node.cost && node.cost.length) {
      html += '<table class="miniTable"><thead><tr><th>游戏内需求</th><th>需要</th><th>持有</th></tr></thead><tbody>';
      node.cost.forEach(function (cost) {
        html += '<tr><td>' + esc(cost.name) + '</td><td class="num">' + esc(cost.need)
          + '</td><td class="num">' + esc(cost.have) + '</td></tr>';
      });
      html += '</tbody></table>';
    }
    if (node.needCC) {
      html += '<p class="small">游戏内需 ' + esc(node.needCC) + ' 魔法石（当前持有 ' + esc(spirit.riche) + '）</p>';
    }
    html += '<p class="small">以上为游戏内需求，仅供参考：编辑器开启 / 关闭节点不消耗素材，也不扣魔法石。</p>';
    html += '<div class="row">';
    if (node.opened) {
      if (node.type !== 'START') {
        html += '<button class="mini" data-spirit-close="' + esc(node.cellId) + '">关闭该节点</button>';
      } else {
        html += '<span class="tag ok">精神树根节点</span>';
      }
    } else if (node.canOpen) {
      html += '<button class="mini" data-spirit-open="' + esc(node.cellId) + '">开启该节点</button>';
    } else {
      html += '<span class="tag">需先开启前置 ' + esc(node.need) + '</span>';
    }
    return html + '</div></div>';
  }

  function bindSpiritSide(d) {
    $('main').querySelectorAll('[data-spirit-open]').forEach(function (button) {
      button.addEventListener('click', function () {
        edit([{ op: 'spirit.open', charaId: d.charaId,
          cellId: Number(button.getAttribute('data-spirit-open')) }]);
      });
    });
    $('main').querySelectorAll('[data-spirit-close]').forEach(function (button) {
      button.addEventListener('click', function () {
        edit([{ op: 'spirit.close', charaId: d.charaId,
          cellId: Number(button.getAttribute('data-spirit-close')) }]);
      });
    });
  }

  // ---- 离线覆盖区面板（移植自 APK 版 1.7.4）
  // 结晶/精神数值走独立覆盖字段 offlinePieceStats / offlineSpiritStats，不动原值，
  // 避免触发服务端 growth.pieceState() 的 unverified_piece_stats 硬校验。
  var FREE_STAT_FIELDS = [['hp', 'HP'], ['attack', '攻击'], ['defense', '防御']];

  function offlineStatPanel(kind, d) {
    var stats = d.offlineStats;
    var forChara = kind === 'spirit';
    if (!stats || !(forChara ? d.userCardId : d.id)) { return ''; }
    var overrides = stats.override || {};
    var hasOverride = Object.keys(overrides).length > 0;
    var html = '<section class="panel freeStats" data-free-panel="' + kind + '"><h2>'
      + (forChara ? '精神强化加成' : '这枚结晶的属性') + '</h2>'
      + '<p class="small">'
      + (forChara ? '仅用于此角色，不改精神树节点。' : '仅用于当前实例，不影响同名结晶。')
      + '留空沿用原值，填 0 即按 0 生效。这条路径不改原值，不会触发服务端的结晶数值校验。</p>'
      + '<div class="freeFields">';
    FREE_STAT_FIELDS.forEach(function (pair) {
      var key = pair[0], label = pair[1];
      var set = Object.prototype.hasOwnProperty.call(overrides, key);
      html += '<label><span>' + label + '</span>'
        + '<span class="small">原值 ' + fmt(stats.original[key]) + '</span>'
        + '<input data-free-field="' + key + '" type="text" inputmode="numeric" autocomplete="off"'
        + ' aria-label="' + label + '自定义值" placeholder="沿用原值" value="'
        + (set ? esc(String(overrides[key])) : '') + '"></label>';
    });
    html += '</div><div class="row freeActions">'
      + '<button class="mini" data-free-apply>应用自定义值</button>'
      + '<button class="mini" data-free-reset' + (hasOverride ? '' : ' disabled') + '>'
      + (forChara ? '还原精神加成' : '还原这枚结晶') + '</button>'
      + (forChara ? '<button class="mini" data-free-reset-all>还原白板和精神加成</button>' : '')
      + '</div></section>';
    return html;
  }

  function bindOfflineStats(kind, d) {
    var host = $('main').querySelector('[data-free-panel="' + kind + '"]');
    if (!host) { return; }
    var forChara = kind === 'spirit';
    var over = d.offlineStats.override || {};
    function operation(suffix) {
      var op = { op: kind + '.' + suffix };
      if (forChara) { op.userCardId = d.userCardId; } else { op.id = d.id; }
      return op;
    }
    var apply = host.querySelector('[data-free-apply]');
    if (apply) {
      apply.addEventListener('click', function () {
        var values = {}, clear = [];
        var inputs = host.querySelectorAll('[data-free-field]');
        for (var i = 0; i < inputs.length; i += 1) {
          var field = inputs[i].getAttribute('data-free-field');
          var raw = inputs[i].value.trim();
          var had = Object.prototype.hasOwnProperty.call(over, field);
          if (!raw) { if (had) { clear.push(field); } continue; }
          if (!/^[0-9]+$/.test(raw) || Number(raw) > 2147483647) {
            fail(new Error('请输入 0 到 2147483647 的整数，或留空沿用原值；未应用改动'));
            inputs[i].focus();
            return;
          }
          var value = Number(raw);
          if (!had || value !== over[field]) { values[field] = value; }
        }
        if (!clear.length && !Object.keys(values).length) {
          toast('数值没有变化');
          return;
        }
        var op = operation('statOverride');
        op.values = values;
        if (clear.length) { op.clearFields = clear; }
        edit([op]);
      });
    }
    var reset = host.querySelector('[data-free-reset]');
    if (reset) {
      reset.addEventListener('click', function () { edit([operation('resetOverrides')]); });
    }
    var both = host.querySelector('[data-free-reset-all]');
    if (both) {
      both.addEventListener('click', function () {
        var op = operation('resetOverrides');
        op.restoreBase = true;
        edit([op]);
      });
    }
  }

  function spiritPanelHtml(d) {
    var spirit = d.spirit || {};
    if (!spirit.treeAvailable) {
      return '<section class="panel"><h2>精神强化（Spirit）</h2><p class="small">'
        + esc(spirit.reason || '该角色没有可用的精神树节点') + '</p></section>';
    }
    var nodes = spirit.nodes || [];
    var selected = null;
    nodes.forEach(function (node) {
      if (String(node.cellId) === String(S.spiritSel)) { selected = node; }
    });
    if (!selected) {
      nodes.forEach(function (node) { if (!selected && node.opened) { selected = node; } });
      if (!selected) { selected = nodes[0]; }
    }
    var totals = spirit.totals || {};
    return '<section class="panel"><h2>精神强化（Spirit）<span class="spacer"></span>'
      + '<span class="small">组 ' + esc(spirit.groupId) + ' · 已开启 ' + esc(spirit.ownedCount) + ' / '
      + esc(spirit.cellCount) + ' · 情感技能 ' + esc(spirit.skillCount) + '</span></h2>'
      + '<div class="spiritWrap">' + spiritTreeSvg(spirit, selected && selected.cellId)
      + spiritSideHtml(selected, spirit) + '</div>'
      + '<div class="kvList"><div class="kv"><span>HP</span><strong>' + fmt(totals.addendHp) + '</strong></div>'
      + '<div class="kv"><span>攻击</span><strong>' + fmt(totals.addendAttack) + '</strong></div>'
      + '<div class="kv"><span>防御</span><strong>' + fmt(totals.addendDefense) + '</strong></div>'
      + '<div class="kv"><span>Accele / Blast / Charge</span><strong>'
      + fmt(totals.addendAccelBonus) + ' / ' + fmt(totals.addendBlastBonus) + ' / '
      + fmt(totals.addendChargeBonus) + '</strong></div></div>'
      + '<div class="row"><button class="mini" data-spirit-clear>清空全部（保留起点）</button>'
      + '<span class="small">开关直接生效：不扣素材、不扣魔法石，也不改持有数量。</span></div></section>'
      + offlineStatPanel('spirit', { userCardId: d.userCardId, offlineStats: spirit.offlineStats });
  }

  // ------------------------------------------------------------ 属性强化

  function attributePanelHtml(d) {
    var a = d.attribute || {};
    var html = '<section class="panel"><h2>属性强化 <span class="tag ok">同属性全体生效</span>'
      + '<span class="spacer"></span><span class="small">' + esc(a.attributeLabel) + ' · 影响 '
      + esc(a.memberCount) + ' 名角色 · 已开启 ' + esc(a.openedCount) + ' / ' + esc(a.cellTotal)
      + ' · 卡片突破 ' + esc(a.cardRevision) + '</span></h2>';
    var stats = ['HP', 'ATTACK', 'DEFENSE'];
    var byStat = {};
    (a.cells || []).forEach(function (cell) {
      if (!byStat[cell.stat]) { byStat[cell.stat] = []; }
      byStat[cell.stat].push(cell);
    });
    html += '<table><thead><tr><th>项目</th><th>阶段</th><th>效果</th><th>需求</th><th>状态</th></tr></thead><tbody>';
    stats.forEach(function (stat) {
      (byStat[stat] || []).forEach(function (cell) {
        var costs = (cell.cost || []).map(function (cost) {
          return esc(cost.name) + ' ' + esc(cost.need) + '（持有 ' + esc(cost.have) + '）';
        }).join('<br>');
        html += '<tr><td>' + esc(cell.statLabel) + '</td><td class="num">突破 ' + esc(cell.revision) + '</td>'
          + '<td class="num">+' + esc(cell.value) + '</td><td class="small">' + costs + '</td><td>';
        if (cell.opened) {
          html += '<span class="tag ok">已开启</span> <button class="mini" data-attr-close="' + esc(cell.cellId)
            + '">关闭</button>';
        } else if (!cell.revisionOk) {
          html += '<span class="tag">需突破 ' + esc(cell.revision) + '</span>';
        } else {
          html += '<button class="mini" data-attr-open="' + esc(cell.cellId) + '">开启</button>';
        }
        html += '</td></tr>';
      });
    });
    html += '</tbody></table>';
    html += '<div class="row"><button class="mini" data-attr-open-all>开启当前突破可用的全部格</button>'
      + '<span class="small">写入 userCharaAtbEnhancementCellList；状态值累加到 userStatusList，总战力按同属性 '
      + esc(a.memberCount) + ' 人结算。需求素材只作展示，开启不消耗。</span></div>';
    html += '<h3 class="sub">受影响的同属性角色</h3><div class="grid wide tight">';
    (a.members || []).forEach(function (member) {
      html += '<div class="tile cat"><div class="row">' + thumb(member.icon, member.name, 'icon')
        + '<div><div class="name">' + esc(member.name) + '</div><div class="id">#' + esc(member.charaId)
        + '</div></div></div></div>';
    });
    return html + '</div></section>';
  }

  // ------------------------------------------------------------ 觉醒与突破

// ------------------------------------------------------------ 剧情（角色 / 衣装）

  function storyRewardText(reward) {
    if (!reward) { return ''; }
    return (reward.name || '—') + (reward.quantity ? ' ×' + reward.quantity : '');
  }

  function storyRowHtml(row, withCostume) {
    var quests = row.quests || [];
    var done = 0;
    quests.forEach(function (quest) { if (quest.cleared) { done += 1; } });
    var title = esc(row.title || ('段 ' + row.sectionId));
    if (withCostume && row.live2dId) {
      title += ' <span class="tag">衣装 ' + esc(row.live2dId)
        + (row.costumeName ? ' · ' + esc(row.costumeName) : '（衣装表未收录）') + '</span>';
    }
    return '<tr><td class="num">' + esc(row.sectionId) + '</td>'
      + '<td>' + title + (row.area ? '<div class="small">' + esc(row.area) + '</div>' : '') + '</td>'
      + '<td class="num">' + esc(row.ap === null || row.ap === undefined ? '—' : row.ap) + '</td>'
      + '<td class="small">' + esc(storyRewardText(row.reward) || '—') + '</td>'
      + '<td class="num">' + esc(done) + ' / ' + esc(quests.length) + '</td>'
      + '<td>' + (row.cleared ? '<span class="tag ok">已通关</span>' : '<span class="tag">未通关</span>') + '</td>'
      + '<td><button class="mini" data-story-set="' + esc(row.sectionId) + '" data-story-value="1">通关</button> '
      + '<button class="mini" data-story-set="' + esc(row.sectionId) + '" data-story-value="0">回退</button></td></tr>';
  }

  function storyTableHtml(rows, withCostume) {
    var head = '<table><thead><tr><th>段</th><th>标题</th><th>AP</th><th>首通奖励</th><th>任务</th><th>状态</th>'
      + '<th>操作</th></tr></thead><tbody>';
    return head + rows.map(function (row) { return storyRowHtml(row, withCostume); }).join('') + '</tbody></table>';
  }

  function storyPanelHtml(d) {
    var st = d.stories || {};
    var charaRows = st.chara || [];
    var costumeRows = st.costume || [];
    var html = '<section class="panel"><h2>角色剧情 <span class="spacer"></span><span class="small">已通关 '
      + esc(st.charaCleared || 0) + ' / ' + esc(charaRows.length) + '</span></h2>';
    html += charaRows.length ? storyTableHtml(charaRows, false)
      : '<p class="small">这个角色没有角色剧情段。</p>';
    html += '</section><section class="panel"><h2>衣装剧情 <span class="spacer"></span><span class="small">已通关 '
      + esc(st.costumeCleared || 0) + ' / ' + esc(costumeRows.length) + '</span></h2>';
    html += costumeRows.length ? storyTableHtml(costumeRows, true)
      : '<p class="small">这个角色没有衣装剧情段。</p>';
    html += '<p class="small">⚠️ 这里只改存档里的通关状态：不会发放首通奖励（道具 / 衣装 / 结晶 / 魔女化身 / 命运宝石都不会进入仓库），'
      + '也不会解锁关卡。「通关」会把整段内所有任务一起置为已通关（缺的行自动补出）；「回退」把任务与段都改回未通关，'
      + '存档里原本是 NONE（无此条件）的任务标记保持不动。</p></section>';
    return html;
  }

  function costumePanelHtml(d) {
    var cos = d.costumes || {};
    var rows = cos.rows || [];
    var html = '<section class="panel"><h2>衣装 <span class="spacer"></span><span class="small">已获取 '
      + esc(cos.ownedCount || 0) + ' / ' + esc(cos.total || 0) + ' · 当前穿着 ' + esc(cos.current || '—')
      + '</span></h2><div class="grid wide">';
    rows.forEach(function (row) {
      html += '<div class="tile cat' + (row.current ? ' current' : '') + '">'
        + '<div class="name">' + esc(row.name || ('衣装 ' + row.live2dId)) + '</div>'
        + '<div class="id">live2dId ' + esc(row.live2dId) + '</div><div class="tags">'
        + (row.current ? '<span class="tag ok">当前穿着</span>' : '')
        + (row.owned ? '<span class="tag ok">已获取</span>' : '<span class="tag">未获取</span>')
        + (row.invalidMaster ? '<span class="tag warn">主数据无此编号 · 会导致游戏读不出存档</span>' : '')
        + (row.default ? '<span class="tag warn">默认服装 · 不可取消</span>' : '')
        + '</div><div class="row">';
      if (row.owned) {
        if (!row.current) {
          html += '<button class="mini" data-costume-equip="' + esc(row.live2dId) + '">设为当前</button>';
        }
        if (!row.default) {
          html += '<button class="mini" data-costume-remove="' + esc(row.live2dId) + '">取消获取</button>';
        }
      } else {
        html += '<button class="mini" data-costume-add="' + esc(row.live2dId) + '">获取</button>';
      }
      html += '</div></div>';
    });
    if (!rows.length) { html += '<p class="small">官方衣装表里没有这个角色的衣装。</p>'; }
    html += '</div><p class="small">默认服装（live2dId 00）永远保持已获取，也不能取消 —— 战斗与剧情都依赖它。'
      + '正在穿着的衣装要先换成别的才能取消获取。</p>'
      + '<div class="row"><button class="mini" data-costume-clean>清理主数据里不存在的衣装</button>'
      + '<span class="small">别人给的存档进不去游戏时，先点这个（会删掉 live2dId 在 MCATBIN1 里查不到的行）</span></div>'
      + '</section>';
    return html;
  }

  function awakePanelHtml(d) {
    var awake = d.awakening || {};
    var card = awake.card || {};
    var evolve = awake.evolve || {};
    var html = '<section class="panel"><h2>觉醒（升星）'
      + '<span class="spacer"></span><span class="small">' + esc(card.rank) + ' → '
      + esc(evolve.nextRank || '已满星') + '</span></h2>';
    html += '<div class="kvList"><div class="kv"><span>当前卡片</span><strong>' + esc(card.name) + ' #'
      + esc(card.cardId) + '</strong></div><div class="kv"><span>下一张</span><strong>'
      + esc(evolve.nextName || '—') + (evolve.nextCard ? ' #' + esc(evolve.nextCard) : '') + '</strong></div>'
      + '<div class="kv"><span>等级</span><strong>' + esc(card.level) + ' / ' + esc(card.maxLevel) + ' '
      + (evolve.levelOk ? '✔' : '（需满级）') + '</strong></div>'
      + '<div class="kv"><span>觉醒费用</span><strong>' + esc(evolve.cost) + ' CC</strong></div>'
      + '<div class="kv"><span>觉醒链</span><strong>' + esc((evolve.chain || []).join(' → ')) + '</strong></div></div>';
    html += '<table class="miniTable"><thead><tr><th>位置</th><th>素材</th><th>需要</th><th>持有</th><th>加成</th>'
      + '<th>状态</th></tr></thead><tbody>';
    (evolve.slots || []).forEach(function (slot) {
      html += '<tr class="' + (slot.done ? 'doneRow' : '') + '"><td class="num">' + esc(slot.target) + '</td>'
        + '<td>' + (slot.icon ? thumb(slot.icon, slot.giftName, 'giftIcon') : '')
        + esc(slot.giftName || ('gift ' + slot.giftId)) + '</td><td class="num">' + esc(slot.quantity) + '</td>'
        + '<td class="num">' + esc(slot.have) + '</td>'
        + '<td class="num">+' + esc(slot.bonusNum) + ' ' + esc(slot.bonusCode) + '</td><td>'
        + (slot.done ? '<span class="tag ok">已填充</span> <button class="mini" data-awake-slot="' + esc(slot.target)
          + '" data-slot-value="0">取消</button>'
          : '<button class="mini" data-awake-slot="' + esc(slot.target) + '" data-slot-value="1">填充</button>')
        + '</td></tr>';
    });
    html += '</tbody></table>'
      + '<div class="row"><button class="mini" data-awake-slot-all="1">填充全部位置</button>'
      + '<button class="mini" data-awake-slot-all="0">清空全部位置</button>'
      + '<span class="small">填充只写 customized1..6 与总战力（每槽 +' + esc(evolve.forcePerSlot)
      + '），不动 gift 持有数；填充后仍可在游戏内自行点觉醒，或用「星级切换」直接换到高星卡片。</span></div>';
    return html + '</section>';
  }

function renderCharaDetail() {
    var panel = S.charaPanel;
    return paintCurrent(api('/api/chara?userCardId=' + encodeURIComponent(S.charaSel)), function (d) {
      var extra = null;
      if (panel === 'attribute') {
        extra = api('/api/view/attribute?charaId=' + encodeURIComponent(d.charaId)).then(function (data) {
          d.attribute = data;
        });
      } else if (panel === 'awake') {
        extra = api('/api/view/awakening?userCardId=' + encodeURIComponent(d.userCardId)).then(function (data) {
          d.awakening = data;
        });
      }
      return paintCurrent(extra || Promise.resolve(), function () { paintCharaDetail(d, panel); });
    });
  }

  function paintCharaDetail(d, panel) {
    var card = d.card || {};
    var html = '<div class="crumbs"><button class="mini" data-back>魔法少女一览</button>'
      + '<span>›</span><button class="mini" data-home>' + esc(d.name) + '</button>'
      + (panel ? '<span>›</span><span class="small">' + esc((charaPanelList().filter(function (item) {
        return item.key === panel;
      })[0] || {}).label || '') + '</span>' : '')
      + '</div>' + charaHeader(d, card);

    if (!panel) {
      html += '<div class="grid wide">';
      charaPanelList().forEach(function (item) {
        html += '<div class="tile cat" data-panel="' + item.key + '">'
          + '<div class="name">' + esc(item.label) + '</div>'
          + '<div class="id">' + esc(item.desc) + '</div></div>';
      });
      html += '</div>';
      var attrBonus = d.charaReadonly.attributeBonus || {};
      var computed = d.charaReadonly.computedStats || {};
      function statRow(label, key, computedValue, bonusValue) {
        return '<div class="kv"><span>' + label + '</span><span class="statEdit">'
          // 当前值只读显示，写入框留空
          + '<span class="num" data-real>' + fmt(card[key]) + '</span>'
          + '<input data-card-stat="' + key + '" type="number" min="1" placeholder="新值" value="">'
          + '<button class="mini" data-stat-save="' + key + '">应用</button>'
          + (bonusValue
            ? '<i class="plus" title="属性强化加成">(+' + fmt(bonusValue) + ')</i>' : '')
          + (computedValue && computedValue !== card[key]
            ? '<i class="drift" title="按等级推算应为 ' + fmt(computedValue) + '">≠ ' + fmt(computedValue) + '</i>'
            : '')
          + '</span></div>';
      }
      html += '<section class="panel"><h2>白板数值'
        + '<span class="spacer"></span><button class="mini" data-stat-restore>一键还原</button></h2>'
        + '<div class="kvList">'
        + statRow('HP', 'hp', computed.hp, attrBonus.hp)
        + statRow('攻击力', 'attack', computed.attack, attrBonus.attack)
        + statRow('防御力', 'defense', computed.defense, attrBonus.defense)
        + '<div class="kv"><span>属性强化合计</span><strong>HP ' + fmt(attrBonus.hp || 0)
        + ' · 攻 ' + fmt(attrBonus.attack || 0) + ' · 防 ' + fmt(attrBonus.defense || 0)
        + '</strong></div>'
        + '<div class="kv"><span>精神强化（addend）</span><strong>HP '
        + fmt(d.charaReadonly.addendHp || 0) + ' · 攻 ' + fmt(d.charaReadonly.addendAttack || 0)
        + ' · 防 ' + fmt(d.charaReadonly.addendDefense || 0) + '</strong></div>'
        + '<div class="kv"><span>Accele / Blast / Charge（精神）</span><strong>'
        + fmt(d.charaReadonly.addendAccelBonus || 0) + ' / ' + fmt(d.charaReadonly.addendBlastBonus || 0)
        + ' / ' + fmt(d.charaReadonly.addendChargeBonus || 0) + '</strong></div></div>'
        + '<p class="small">白板可直接改：游戏只校验非负整数，不比对等级推算值。'
        + '「一键还原」按当前等级与成长曲线重算。<code>(+N)</code> 是属性强化的加成，'
        + '精神强化写入 <code>addend*</code>，都不影响白板。</p>'
        + '<div class="kvList forcesRow"><div class="kv"><span>总战力（userTotalForces）</span>'
        + '<strong>' + fmt(d.totalForces || 0) + '</strong></div></div>'
        + '<p class="small">总战力按增量维护：改白板时会自动同步同样的差值，'
        + '战斗结算不会算出负增量（那会返回 409）。</p></section>';
    } else {
      html += charaPanelHtml(panel, d, card);
    }

    $('main').innerHTML = html;
    var back = $('main').querySelector('[data-back]');
    if (back) {
      back.addEventListener('click', function () {
        S.charaSel = null;
        S.charaPanel = null;
        S.spiritSel = null;
        render();
      });
    }
    var home = $('main').querySelector('[data-home]');
    if (home) {
      home.addEventListener('click', function () {
        S.charaPanel = null;
        S.spiritSel = null;
        render();
      });
    }
    // 白板数值：逐项应用 + 一键还原
    $('main').querySelectorAll('[data-stat-save]').forEach(function (button) {
      button.addEventListener('click', function () {
        var field = button.getAttribute('data-stat-save');
        var input = $('main').querySelector('[data-card-stat="' + field + '"]');
        var value = readRequiredInteger(input, 1);
        if (value === null) { return; }
        edit([{ op: 'card.set', userCardId: card.id, field: field, value: value }]);
      });
    });
    var restore = $('main').querySelector('[data-stat-restore]');
    if (restore) {
      restore.addEventListener('click', function () {
        edit([{ op: 'card.restoreStats', userCardId: card.id }]);
      });
    }
    var delBtn = $('main').querySelector('[data-chara-delete]');
    if (delBtn) {
      delBtn.addEventListener('click', function () {
        var uid = delBtn.getAttribute('data-chara-delete');
        // 删完要退出详情页：这个角色已经没了，再按 userCardId 查会报找不到
        edit([{ op: 'chara.delete', userCardId: uid }], function () {
          S.charaSel = null;
          S.charaPanel = null;
          S.spiritSel = null;
          render();
        });
      });
    }
    bindOfflineStats('spirit', { userCardId: d.userCardId,
      offlineStats: (d.spirit || {}).offlineStats });
    $('main').querySelectorAll('[data-panel]').forEach(function (tile) {
      tile.addEventListener('click', function () {
        S.charaPanel = tile.getAttribute('data-panel');
        S.spiritSel = null;
        render();
      });
    });
    $('main').querySelectorAll('[data-apply]').forEach(function (button) {
      button.addEventListener('click', function () {
        var row = button.closest('[data-spec]');
        var spec = JSON.parse(row.getAttribute('data-spec'));
        var input = row.querySelector('[data-field]');
        var raw = input.value;
        var value;
        if (spec.field === 'enabled') {
          value = raw === '1';
        } else if (spec.field === 'live2dId') {
          value = raw;
        } else {
          value = spec.field === 'level' ? readRequiredInteger(input, 1, card.maxLevel || null) : readRequiredInteger(input);
          if (value === null) { return; }
        }
        var op = { op: spec.op, field: spec.field, value: value };
        if (spec.op === 'card.set') { op.id = spec.id; } else { op.userCardId = spec.userCardId; }
        edit([op]);
      });
    });
    $('main').querySelectorAll('[data-swap-card]').forEach(function (button) {
      button.addEventListener('click', function () {
        edit([{ op: 'card.swap', userCardId: d.userCardId,
          cardId: Number(button.getAttribute('data-swap-card')) }], function () {
          // 换卡后 userCardId 指针变成新卡实例，详情页用旧 id 查会报找不到
          S.charaSel = null;
          render();
        });
      });
    });
    bindSpiritSide(d);
    $('main').querySelectorAll('[data-spirit-node]').forEach(function (node) {
      node.addEventListener('click', function () {
        var cellId = node.getAttribute('data-spirit-node');
        S.spiritSel = cellId;
        // 只换选中态与右侧详情，不整页重绘：滚动位置与树的位置都不动。
        var tree = $('main').querySelector('svg.spiritTree');
        if (tree) {
          tree.querySelectorAll('.spiritNode.sel').forEach(function (item) {
            item.classList.remove('sel');
          });
          node.classList.add('sel');
        }
        var spirit = d.spirit || {};
        var picked = null;
        (spirit.nodes || []).forEach(function (item) {
          if (String(item.cellId) === String(cellId)) { picked = item; }
        });
        var side = $('main').querySelector('.spiritSide');
        if (side) {
          side.outerHTML = spiritSideHtml(picked, spirit);
          bindSpiritSide(d);
        }
      });
    });
    var clearSpirit = $('main').querySelector('[data-spirit-clear]');
    if (clearSpirit) {
      clearSpirit.addEventListener('click', function () {
        if (!window.confirm('关闭这个角色的全部精神节点（保留起点）？')) { return; }
        edit([{ op: 'spirit.close', charaId: d.charaId, all: true }]);
      });
    }
    $('main').querySelectorAll('[data-attr-open]').forEach(function (button) {
      button.addEventListener('click', function () {
        edit([{ op: 'attribute.open', charaId: d.charaId,
          cellId: Number(button.getAttribute('data-attr-open')) }]);
      });
    });
    $('main').querySelectorAll('[data-attr-close]').forEach(function (button) {
      button.addEventListener('click', function () {
        edit([{ op: 'attribute.close', charaId: d.charaId,
          cellId: Number(button.getAttribute('data-attr-close')) }]);
      });
    });
    var attrAll = $('main').querySelector('[data-attr-open-all]');
    if (attrAll) {
      attrAll.addEventListener('click', function () {
        edit([{ op: 'attribute.open', charaId: d.charaId, all: true }]);
      });
    }
    $('main').querySelectorAll('[data-doppel-set]').forEach(function (button) {
      button.addEventListener('click', function () {
        edit([{ op: 'doppel.set', charaId: d.charaId,
          unlocked: button.getAttribute('data-doppel-set') === '1' }]);
      });
    });
    var costumeClean = $('main').querySelector('[data-costume-clean]');
    if (costumeClean) {
      costumeClean.addEventListener('click', function () {
        edit([{ op: 'costume.clean' }]);
      });
    }
    $('main').querySelectorAll('[data-costume-add]').forEach(function (button) {
      button.addEventListener('click', function () {
        edit([{ op: 'costume.add', charaId: d.charaId,
          live2dId: button.getAttribute('data-costume-add') }]);
      });
    });
    $('main').querySelectorAll('[data-costume-remove]').forEach(function (button) {
      button.addEventListener('click', function () {
        edit([{ op: 'costume.remove', charaId: d.charaId,
          live2dId: button.getAttribute('data-costume-remove') }]);
      });
    });
    $('main').querySelectorAll('[data-costume-equip]').forEach(function (button) {
      button.addEventListener('click', function () {
        edit([{ op: 'costume.equip', charaId: d.charaId,
          live2dId: button.getAttribute('data-costume-equip') }]);
      });
    });
    $('main').querySelectorAll('[data-story-set]').forEach(function (button) {
      button.addEventListener('click', function () {
        edit([{ op: 'story.set', charaId: d.charaId,
          sectionId: Number(button.getAttribute('data-story-set')),
          cleared: button.getAttribute('data-story-value') === '1' }]);
      });
    });
    $('main').querySelectorAll('[data-awake-slot]').forEach(function (button) {
      button.addEventListener('click', function () {
        edit([{ op: 'awake.slot', userCardId: d.userCardId,
          targets: [Number(button.getAttribute('data-awake-slot'))],
          value: button.getAttribute('data-slot-value') === '1' }]);
      });
    });
    $('main').querySelectorAll('[data-awake-slot-all]').forEach(function (button) {
      button.addEventListener('click', function () {
        edit([{ op: 'awake.slot', userCardId: d.userCardId,
          value: button.getAttribute('data-awake-slot-all') === '1' }]);
      });
    });
  }

  // ------------------------------------------------------------ 记忆结晶

  var PIECE_TYPE_LABEL = { ABILITY: '能力', SKILL: '技能' };

  function pieceRankLabel(rank) {
    var text = String(rank || '');
    var match = text.match(/RANK_(\d)/);
    return match ? ('\u2605' + match[1]) : text;
  }

  function pieceTypeLabel(type) {
    return PIECE_TYPE_LABEL[type] || type || '';
  }

  function selectOptions(values, current, labelFn) {
    var html = '<option value="">全部</option>';
    (values || []).forEach(function (value) {
      html += '<option value="' + esc(value) + '"' + (String(value) === String(current) ? ' selected' : '') + '>'
        + esc(labelFn ? labelFn(value) : value) + '</option>';
    });
    return html;
  }

  function deckTagHtml(slot) {
    return '<span class="tag">' + esc(slot.name) + ' · 第' + esc(slot.member) + '位 · 槽' + esc(slot.slot) + '</span>';
  }

  // The inventory and the Add dialog show the same archive's owned characters.
  function pieceFilterCharacters() {
    var rows = [], seen = new Set(), limit = 200;
    function read(offset) {
      return api('/api/view/charas?limit=' + limit + '&offset=' + offset).then(function (data) {
        var page = data.rows || [];
        page.forEach(function (row) {
          if (!seen.has(row.charaId)) {
            seen.add(row.charaId);
            rows.push({ charaId: row.charaId, name: row.name });
          }
        });
        var next = offset + page.length;
        if (page.length && next < data.total) { return read(next); }
        return { rows: rows, partial: next < data.total };
      }).catch(function () { return { rows: rows, partial: true }; });
    }
    return read(0);
  }

  function renderPieces() {
    if (S.pieceSel) { return renderPieceDetail(); }
    var tabId = 'pieces';
    var page = pageOf(tabId);
    var limit = 200;
    var filter = S.pieceFilter;
    var url = '/api/view/pieces?offset=' + page.offset + '&limit=' + limit
      + '&q=' + encodeURIComponent(page.q || '')
      + '&rank=' + encodeURIComponent(filter.rank || '')
      + '&type=' + encodeURIComponent(filter.type || '')
      + '&limitMode=' + encodeURIComponent(filter.limit || '')
      + '&charaId=' + encodeURIComponent(filter.charaId || '')
      + '&sort=' + encodeURIComponent(filter.sort || '')
      + '&order=' + encodeURIComponent(filter.order || 'desc')
      + '&keyword=' + encodeURIComponent(filter.keyword || '');
    var charaPromise = pieceFilterCharacters();
    return paintCurrent(Promise.all([api(url), charaPromise]), function (results) {
      var data = results[0];
      var charaRows = (results[1] && results[1].rows) || [];
      var html = '<div class="toolbar"><input type="text" data-search placeholder="搜索结晶名称或 pieceId">'
        + '<select data-rank-filter>' + selectOptions(data.ranks, filter.rank) + '</select>'
        + '<select data-type-filter>' + selectOptions(data.types, filter.type, pieceTypeLabel) + '</select>'
        + '<select data-limit-filter>'
        + '<option value="">限制：全部</option>'
        + '<option value="limited"' + (filter.limit === 'limited' ? ' selected' : '') + '>限制：仅限指定角色</option>'
        + '<option value="free"' + (filter.limit === 'free' ? ' selected' : '') + '>限制：通用</option>'
        + '</select>'
        + '<select data-chara-filter><option value="">角色：全部</option>'
        + charaRows.map(function (row) {
            return '<option value="' + esc(row.charaId) + '"'
              + (String(row.charaId) === String(filter.charaId) ? ' selected' : '') + '>'
              + esc(row.name) + '</option>';
          }).join('')
        + '</select>'
        + pieceSortSelect(filter.sort)
        + pieceOrderSelect(filter.order)
        + '<input type="text" data-keyword-filter placeholder="技能关键词" value="'
        + esc(filter.keyword || '') + '">'
        + '<button class="mini" type="button" data-keyword-filter-go="1">搜索</button>'
        + (results[1].partial ? '<span class="small">角色列表未完整载入</span>' : '')
        + '<button data-add>添加记忆结晶…</button>'
        + '<button data-all-piece>全部等级设为…</button><span class="spacer"></span>'
        + '<span class="small">共 ' + data.total + ' 枚（同种可有多枚）· 点卡片看详情</span></div>';
      html += '<div class="grid wide">';
      data.rows.forEach(function (row) {
        html += '<div class="tile cat pieceTile" data-piece="' + esc(row.id) + '">'
          + thumb(row.icon, row.name, 'icon')
          + '<div class="name">' + esc(row.name) + '</div>'
          + '<div class="id">#' + esc(row.pieceId) + ' · ' + esc(pieceTypeLabel(row.type)) + ' · ' + esc(row.rank || '') + '</div>'
          + ((row.limitCharaNames && row.limitCharaNames.length) || (row.decks && row.decks.length)
            ? '<div class="tags">'
              + (row.limitCharaNames || []).map(function (name) {
                  return '<span class="tag warn">仅限 ' + esc(name) + '</span>';
                }).join('')
              + (row.decks || []).map(deckTagHtml).join('') + '</div>'
            : '')
          + '<div class="lvLine"><span>Lv ' + esc(row.level) + ' / ' + esc(row.maxLevel || '?')
          + '</span><span>突破 ' + esc(row.lbCount) + ' / 4</span></div>'
          + pieceStatsLine(row)
          + pieceSkillLine(row)
          + '</div>';
      });
      html += '</div>' + pagerHtml(data.total, limit, page);
      $('main').innerHTML = html;
      searchBox(tabId, '搜索结晶', render);
      bindPager(tabId, limit, render);
      var rankSelect = $('main').querySelector('[data-rank-filter]');
      if (rankSelect) {
        rankSelect.addEventListener('change', function () {
          filter.rank = rankSelect.value;
          page.offset = 0;
          render();
        });
      }
      var typeSelect = $('main').querySelector('[data-type-filter]');
      if (typeSelect) {
        typeSelect.addEventListener('change', function () {
          filter.type = typeSelect.value;
          page.offset = 0;
          render();
        });
      }
      var sortSelect = $('main').querySelector('[data-piece-sort]');
      if (sortSelect) {
        sortSelect.addEventListener('change', function () {
          filter.sort = sortSelect.value;
          page.offset = 0;
          render();
        });
      }
      var orderSelect = $('main').querySelector('[data-piece-order]');
      if (orderSelect) {
        orderSelect.addEventListener('change', function () {
          filter.order = orderSelect.value;
          page.offset = 0;
          render();
        });
      }
      var keywordInput = $('main').querySelector('[data-keyword-filter]');
      if (keywordInput) {
        var applyKeyword = function () {
          filter.keyword = keywordInput.value.trim();
          page.offset = 0;
          render();
        };
        keywordInput.addEventListener('change', applyKeyword);
        keywordInput.addEventListener('keydown', function (event) {
          if (event.key !== 'Enter') { return; }
          event.preventDefault();
          applyKeyword();
        });
        // 移动端软键盘没有回车键，靠这个按钮提交
        var keywordGo = $('main').querySelector('[data-keyword-filter-go]');
        if (keywordGo) {
          keywordGo.addEventListener('click', function () {
            applyKeyword();
            if (keywordInput.blur) { keywordInput.blur(); }
          });
        }
      }
      var limitSelect = $('main').querySelector('[data-limit-filter]');
      if (limitSelect) {
        limitSelect.addEventListener('change', function () {
          filter.limit = limitSelect.value;
          page.offset = 0;
          render();
        });
      }
      var charaSelect = $('main').querySelector('[data-chara-filter]');
      if (charaSelect) {
        charaSelect.addEventListener('change', function () {
          filter.charaId = charaSelect.value;
          page.offset = 0;
          render();
        });
      }
      $('main').querySelectorAll('[data-piece]').forEach(function (tile) {
        tile.addEventListener('click', function (event) {
          if (event.target.closest('input, button')) { return; }
          S.pieceSel = tile.getAttribute('data-piece');
          render();
        });
      });
      $('main').querySelector('[data-add]').addEventListener('click', function () { openPiecePicker(results[1]); });
      var bulk = $('main').querySelector('[data-all-piece]');
      if (bulk) {
        bulk.addEventListener('click', function () {
          var value = window.prompt('把所有记忆结晶等级设为（超出上限按上限）', '30');
          if (value === null) { return; }
          var level = readInteger(value, 1, 50);
          if (level !== null) { edit([{ op: 'piece.setAllLevels', level: level }]); }
        });
      }
    });
  }

  function pieceFieldHtml(label, field, value, editable, max) {
    // 当前值只读显示，写入框留空。
    return '<div class="fieldRow"><label>' + esc(label) + '</label>'
      + '<span class="num" data-real>' + fmt(value) + '</span>'
      + '<input data-piece-field="' + esc(field) + '" type="number" min="' + (field === 'level' ? 1 : 0) + '"'
      + (max === undefined ? '' : ' max="' + esc(max) + '"')
      + ' placeholder="新值" value=""' + (editable ? '' : ' disabled') + '>'
      + '<button class="mini" data-piece-apply="' + esc(field) + '"' + (editable ? '' : ' disabled') + '>应用</button></div>';
  }

  function renderPieceDetail() {
    return paintCurrent(api('/api/view/piece?id=' + encodeURIComponent(S.pieceSel)), function (d) {
      var html = '<div class="crumbs"><button class="mini" data-piece-back>记忆结晶一览</button>'
        + '<span>›</span><span class="small">' + esc(d.name) + '</span></div>';
      html += '<section class="panel charaHead">' + thumb(d.icon, d.name, 'charaFace')
        + '<div><h2>' + esc(d.name) + ' <span class="small">#' + esc(d.pieceId) + '</span></h2>'
        + '<p class="small">' + esc(d.rank || '') + ' · ' + esc(pieceTypeLabel(d.type))
        + (d.attribute ? ' · ' + esc(d.attribute) : '') + (d.kind ? ' · ' + esc(d.kind) : '') + '</p>'
        + '<div class="tags"><span class="tag">Lv ' + esc(d.level) + ' / ' + esc(d.maxLevel || '?') + '</span>'
        + '<span class="tag">突破 ' + esc(d.lbCount) + ' / 4</span>'
        + '<span class="tag ok">HP ' + fmt(d.hp) + '</span>'
        + '<span class="tag ok">攻 ' + fmt(d.attack) + '</span>'
        + '<span class="tag ok">防 ' + fmt(d.defense) + '</span>'
        + (d.limitCharaNames || []).map(function (name) {
            return '<span class="tag warn">仅限 ' + esc(name) + '</span>';
          }).join('')
        + '</div></div></section>';

      html += '<section class="panel"><h2>等级与突破 <span class="tag ok">可回退</span>'
        + '<span class="spacer"></span><span class="small">Lv ' + esc(d.level) + ' / '
        + esc(d.maxLevel || '?') + ' · 突破 ' + esc(d.lbCount) + ' / 4</span></h2>'
        + pieceFieldHtml('等级（上限 ' + (d.maxLevel || '?') + '）', 'level', d.level, d.editable, d.maxLevel || 50)
        + pieceFieldHtml('突破（0-4）', 'lbCount', d.lbCount, d.editable, 4)
        + '<p class="small">HP / 攻击 / 防御由等级与突破按游戏公式推算，不能直接改。</p>'
        + '<div class="row"><button class="mini" data-piece-remove>移出这枚结晶</button></div></section>';

      if ((d.skills || []).length) {
        html += '<section class="panel"><h2>技能</h2>';
        d.skills.forEach(function (skill) {
          var meta = [];
          if (skill.intervalTurn) { meta.push('冷却 ' + skill.intervalTurn + ' 回合'); }
          if (skill.unlockAt) { meta.push('满破（突破 ' + skill.unlockAt + '）后生效'); }
          if (skill.active === false) { meta.push('当前不生效'); }
          html += '<div class="skillRow' + (skill.active === false ? ' locked' : '') + '">'
            + '<div class="skillHead">' + esc(skill.name || ('技能 ' + skill.skillId))
            + (meta.length ? '<span class="small">（' + esc(meta.join('，')) + '）</span>' : '') + '</div>'
            + '<div class="small">' + esc(nl(skill.description)) + '</div></div>';
        });
        html += '</section>';
      }

      html += '<section class="panel"><h2>描述</h2><p class="pieceDesc">' + esc(nl(d.description) || '—') + '</p>'
        + (d.illustrator ? '<p class="small">画师：' + esc(d.illustrator) + '</p>' : '') + '</section>';

      html += '<section class="panel"><h2>编成到的队伍</h2>';
      if ((d.decks || []).length) {
        html += '<div class="kvList">';
        d.decks.forEach(function (slot) {
          html += '<div class="kv"><span>' + esc(slot.name) + '</span><strong>'
            + (slot.charaName ? esc(slot.charaName) + ' · ' : '')
            + '第 ' + esc(slot.member) + ' 位 · 槽 ' + esc(slot.slot) + '</strong></div>';
        });
        html += '</div>';
      } else {
        html += '<p class="small">这枚结晶目前没有编成在任何队伍里。</p>';
      }
      html += '</section>';
      html += offlineStatPanel('piece', d);

      $('main').innerHTML = html;
      bindOfflineStats('piece', d);
      var back = $('main').querySelector('[data-piece-back]');
      back.addEventListener('click', function () {
        S.pieceSel = null;
        render();
      });
      var removeButton = $('main').querySelector('[data-piece-remove]');
      if (removeButton) {
        removeButton.addEventListener('click', function () {
          if (!window.confirm('把这枚结晶移出存档？')) { return; }
          S.pieceSel = null;
          edit([{ op: 'piece.delete', id: d.id }]);
        });
      }
      $('main').querySelectorAll('[data-piece-apply]').forEach(function (button) {
        button.addEventListener('click', function () {
          var field = button.getAttribute('data-piece-apply');
          var input = $('main').querySelector('[data-piece-field="' + field + '"]');
          var value = readRequiredInteger(input);
          if (value === null) { return; }
          edit([{ op: 'piece.set', id: d.id, field: field, value: value }]);
        });
      });
    });
  }

  // 游戏的格子编号是「按列、从下往上」：
  //   3 6 9
  //   2 5 8
  //   1 4 7
  var POSITION_VISUAL_ORDER = [3, 6, 9, 2, 5, 8, 1, 4, 7];

  function positionGridHtml(position, helper) {
    var current = Number(position);
    var html = '<span class="posGrid' + (helper ? ' helper' : '')
      + '" title="九宫格位置 ' + esc(position || '') + '">';
    POSITION_VISUAL_ORDER.forEach(function (slot) {
      html += '<i class="' + (slot === current ? 'on' : '') + '"></i>';
    });
    return html + '</span>';
  }

  function starsHtml(count) {
    if (!count) { return ''; }
    var stars = '';
    for (var index = 0; index < count; index += 1) { stars += '★'; }
    return '<span class="stars" title="' + esc(count) + ' 星级">' + stars + '</span>';
  }

  function statChip(label, value, bonus) {
    return '<span class="statChip">' + esc(label) + ' <b>' + fmt(value) + '</b>'
      + (bonus ? ' <i class="plus">(+' + fmt(bonus) + ')</i>' : '') + '</span>';
  }

  function deckSlotHtml(deck, item, detailed) {
    var kind = item.kind || 'member';
    var slotText = (item.slot === null || item.slot === undefined) ? '' : item.slot;
    var html = '<div class="deckSlot' + (kind === 'helper' ? ' helperSlot' : '')
      + (kind === 'empty' ? ' emptySlot' : '') + '" data-member="' + esc(slotText) + '">';
    if (kind === 'helper') {
      html += '<div class="deckMember helper"><div class="memberText">'
        + '<div class="name">支援（好友）' + positionGridHtml(item.position, true) + '</div>'
        + '<div class="id">格 ' + esc(item.position) + ' · 好友填充</div></div></div>'
        + '<div class="deckPieces"><span class="small">这一格不占自己的角色与结晶</span></div>'
        + '<div class="row">'
        + (deck.editable ? '<button class="mini" data-deck-helper>调整支援位</button>'
          : '<span class="small">只读编成</span>')
        + '</div>';
      return html + '</div>';
    }
    if (kind === 'empty') {
      html += '<div class="deckMember empty">空位' + positionGridHtml(item.position, false) + '</div>'
        + '<div class="deckPieces"><span class="small">格 ' + esc(item.position) + ' 空着</span></div>'
        + '<div class="row">'
        + (deck.editable ? '<button class="mini" data-empty-position="' + esc(item.position) + '">放入角色</button>'
          : '<span class="small">只读编成</span>')
        + '</div>';
      return html + '</div>';
    }
    if (item.userCardId) {
      html += '<div class="deckMember row" data-goto-chara="' + esc(item.userCardId) + '">'
        + thumb(item.face || item.icon, item.name, 'faceIcon')
        + '<div class="memberText"><div class="name">' + esc(item.name) + starsHtml(item.rankStars)
        + positionGridHtml(item.position, false) + '</div>'
        + '<div class="id">Lv ' + esc(item.level) + ' · Magia ' + esc(item.magiaLevel)
        + ' · ' + (item.doppelUnlocked ? 'Doppel 已解锁' : 'Doppel 未解锁') + '</div>'
        + '<div class="stats">'
        + statChip('HP', item.total ? item.total.hp : 0, item.attributeBonus ? item.attributeBonus.hp : 0)
        + statChip('攻', item.total ? item.total.attack : 0, item.attributeBonus ? item.attributeBonus.attack : 0)
        + statChip('防', item.total ? item.total.defense : 0, item.attributeBonus ? item.attributeBonus.defense : 0)
        + '</div></div></div>';
    } else {
      html += '<div class="deckMember empty">空位</div>';
    }
    html += '<div class="deckPieces">';
    (item.pieces || []).forEach(function (piece) {
      html += '<div class="deckPiece" data-goto-piece="' + esc(piece.id) + '">'
        + thumb(piece.icon, piece.name, 'pieceMini')
        + '<span>' + esc(piece.name) + '</span>'
        + '<span class="small pieceLvText">Lv ' + esc(piece.level) + ' 突 ' + esc(piece.lbCount) + '</span>'
        + (deck.editable ? '<button class="mini" data-deck-piece-remove="1" data-slot="' + esc(piece.slot)
          + '">×</button>' : '') + '</div>';
    });
    if (!(item.pieces || []).length) {
      html += '<span class="small">无结晶</span>';
    }
    var capacity = item.pieceCapacity || 1;
    html += '<span class="small capacityHint">结晶 ' + (item.pieces || []).length + ' / '
      + capacity + '</span></div><div class="row">';
    if (deck.editable) {
      html += '<button class="mini" data-deck-member="' + esc(item.slot) + '">'
        + (item.userCardId ? '更换角色' : '放入角色') + '</button>';
      if (item.userCardId) {
        html += '<button class="mini" data-deck-member-remove="' + esc(item.slot) + '">移除</button>';
        if ((item.pieces || []).length < capacity) {
          html += '<button class="mini" data-deck-piece-add="' + esc(item.slot) + '">加结晶</button>';
        }
        html += ''
          + (detailed ? '<button class="mini" data-deck-swap="' + esc(item.slot) + '">换位…</button>' : '');
      }
    } else {
      html += '<span class="small">只读编成</span>';
    }
    return html + '</div></div>';
  }

  var DECK_KIND_LABEL = { quest: '任务编队', support: '支援编成', arena: '镜界队伍', stage: '舞台对战', other: '其他编成' };

  function deckBoardHtml(deck) {
    var cells = {};
    (deck.layout || []).forEach(function (item) {
      if (item.position) { cells[item.position] = item; }
    });
    var html = '<div class="deckBoard">';
    POSITION_VISUAL_ORDER.forEach(function (slot) {
      var item = cells[slot];
      var buff = (deck.formationSkills || {})[String(slot)];
      var cls = 'boardCell' + (item ? ' ' + item.kind : '') + (buff ? ' effective' : '');
      var inner = '<span class="pos">' + slot + '</span>';
      if (buff) {
        inner += '<img class="buffMark" src="' + esc(attrIconUrl(buff.attribute))
          + '" title="' + esc(buff.description || buff.name || '') + '" alt="' + esc(buff.attribute || '') + '">';
      }
      if (item && item.userCardId) {
        inner += '<img class="boardFace" loading="lazy" src="' + esc(item.face || item.icon)
          + '" alt="' + esc(item.name || '') + '">';
        inner += '<span class="who">' + esc(item.name || '') + '</span>';
      } else if (item && item.kind === 'helper') {
        inner += '<span class="whoCenter">支援</span>';
      } else {
        inner += '<span class="whoCenter empty">空位</span>';
      }
      html += '<div class="' + cls + '">' + inner + '</div>';
    });
    return html + '</div>';
  }

  function attrIconUrl(attribute) {
    var key = String(attribute || 'ALL').toLowerCase();
    return '/assets/attr/' + key + '.png';
  }

  function formationBuffListHtml(deck) {
    var skills = deck.formationSkills || {};
    var keys = Object.keys(skills);
    if (!keys.length) {
      return '<p class="small">这个阵型没有额外的强化格。</p>';
    }
    var html = '<div class="kvList">';
    keys.sort(function (a, b) { return Number(a) - Number(b); }).forEach(function (slot) {
      var info = skills[slot] || {};
      html += '<div class="kv"><span>强化格 ' + esc(slot) + '</span><strong>'
        + esc(info.description || info.name || '') + '</strong></div>';
    });
    return html + '</div>';
  }

  function deckSummaryHtml(deck) {
    return '<div class="kvList">'
      + '<div class="kv"><span>编成类型</span><strong>' + esc(DECK_KIND_LABEL[deck.kind] || deck.kind)
      + ' · deckType ' + esc(deck.deckType) + '</strong></div>'
      + '<div class="kv"><span>阵型</span><strong>' + esc(deck.formationName || ('#' + deck.formationSheetId))
      + '（格子 ' + esc((deck.formationSlots || []).join(' / ')) + '）</strong></div>'
      + '<div class="kv"><span>成员</span><strong>' + esc(deck.memberCount) + ' / 4</strong></div>'
      + '<div class="kv"><span>结晶</span><strong>' + esc(deck.pieceCount) + '</strong></div>'
      + '</div>';
  }

  function renderDecks() {
    if (S.deckSel) { return renderDeckDetail(); }
    return paintCurrent(api('/api/view/decks'), function (data) {
      var questDecks = (data.decks || []).filter(function (deck) { return deck.kind === 'quest'; });
      var others = (data.decks || []).filter(function (deck) { return deck.kind !== 'quest'; });
      var html = '<div class="toolbar"><span class="small">任务编队 ' + questDecks.length + ' 个</span>'
        + '<button data-formation-manage>阵型管理…</button>'
        + '<span class="spacer"></span><span class="small">点编队进入详情；九宫格是该格在阵型里的站位</span></div>';
      questDecks.forEach(function (deck) {
        html += '<section class="panel deckCard" data-deck="' + esc(deck.deckType) + '" data-deck-open="' + esc(deck.deckType) + '">'
          + '<h2>' + esc(deck.name) + ' <span class="tag">' + esc(DECK_KIND_LABEL[deck.kind]) + '</span>'
          + '<span class="spacer"></span><span class="small">成员 ' + esc(deck.memberCount)
          + ' / 4 · 结晶 ' + esc(deck.pieceCount) + '</span></h2>';
        html += '<p class="small">阵型：' + esc(deck.formationName || ('#' + deck.formationSheetId))
          + '（格子 ' + esc((deck.formationSlots || []).join(' / ')) + '）'
          + (deck.editable ? ' <button class="mini" data-deck-formation>更换阵型</button>' : '')
          + '</p>';
        html += '<div class="deckGrid">';
        (deck.layout || deck.members).forEach(function (item) {
          html += deckSlotHtml(deck, item, false);
        });
        html += '</div></section>';
      });
      if (!questDecks.length) {
        html += '<div class="empty">存档里没有任务编队。</div>';
      }
      if (others.length) {
        html += '<p class="small">存档里另有 ' + others.length + ' 个非任务编成：'
          + others.map(function (deck) {
              return '<button class="mini" data-deck-other="' + esc(deck.deckType) + '">'
                + esc(DECK_KIND_LABEL[deck.kind] || deck.kind) + ' · ' + esc(deck.name) + '</button>';
            }).join(' ')
          + '（只读，支援编成按属性出位，镜界/舞台对战另有规则）</p>';
      }
      $('main').innerHTML = html;

      var manage = $('main').querySelector('[data-formation-manage]');
      if (manage) {
        manage.addEventListener('click', openFormationManager);
      }
      $('main').querySelectorAll('[data-deck-other]').forEach(function (button) {
        button.addEventListener('click', function () {
          S.deckSel = String(button.getAttribute('data-deck-other'));
          render();
        });
      });
      bindDeckSection(questDecks);
    });
  }

  var SUPPORT_LABEL = {
    ALL: 'ALL（不限属性）', FIRE: '火', WATER: '水', TIMBER: '木', LIGHT: '光', DARK: '暗',
  };

  function renderDeckDetail() {
    return paintCurrent(api('/api/view/decks'), function (data) {
      var deck = (data.decks || []).filter(function (item) {
        return String(item.deckType) === String(S.deckSel);
      })[0];
      if (!deck) {
        S.deckSel = null;
        fail(new Error('找不到这个编成'));
        return renderDecks();
      }
      var html = '<div class="crumbs"><button class="mini" data-deck-back>队伍一览</button>'
        + '<span>›</span><span class="small">' + esc(deck.name) + '</span></div>';
      html += '<div data-deck="' + esc(deck.deckType) + '">';
      html += '<section class="panel"><h2>' + esc(deck.name) + ' <span class="tag">'
        + esc(DECK_KIND_LABEL[deck.kind] || deck.kind) + '</span>'
        + '<span class="spacer"></span><span class="small">成员 ' + esc(deck.memberCount)
        + '</span></h2>' + deckSummaryHtml(deck);

      if (deck.kind === 'support') {
        html += '<p class="small">支援编成有 6 个按属性的槽位（ALL / 火 / 水 / 木 / 光 / 暗），没有阵型与九宫格，'
          + '这一页只做查看。</p></section>';
        html += '<section class="panel"><h2>属性槽位</h2><div class="grid wide">';
        (deck.layout || []).forEach(function (item) {
          html += '<div class="tile"><div class="name">'
            + esc(SUPPORT_LABEL[item.attribute] || ('槽 ' + esc(item.slot))) + '</div>';
          if (item.userCardId) {
            html += '<div class="row">' + thumb(item.face || item.icon, item.name, 'faceIcon')
              + '<div><div class="name">' + esc(item.name) + '</div>'
              + '<div class="id">Lv ' + esc(item.level) + ' · 突破 ' + esc(item.revision) + '</div></div></div>';
          } else {
            html += '<div class="id">空位</div>';
          }
          html += '</div>';
        });
        html += '</div></section></div>';
        $('main').innerHTML = html;
        var backBtn = $('main').querySelector('[data-deck-back]');
        if (backBtn) {
          backBtn.addEventListener('click', function () {
            S.deckSel = null;
            render();
          });
        }
        return;
      }

      html += '<div class="row">'
        + (deck.editable ? '<button class="mini" data-deck-formation>更换阵型</button>' : '')
        + '<button class="mini" data-formation-manage>阵型管理…</button>'
        + '</div></section>';
      html += '<section class="panel"><h2>站位总览</h2>' + deckBoardHtml(deck)
        + formationBuffListHtml(deck)
        + '<p class="small">格子编号按游戏规则（3 6 9 / 2 5 8 / 1 4 7），角标「强」就是阵型的强化格。</p></section>';
      html += '<section class="panel"><h2>成员与结晶</h2><div class="deckGrid detail">';
      (deck.layout || []).forEach(function (item) {
        html += deckSlotHtml(deck, item, true);
      });
      html += '</div>';
      if (!deck.editable) {
        html += '<p class="small">这个编成不是任务编队，页面只做查看。</p>';
      }
      html += '</section></div>';
      $('main').innerHTML = html;

      var back = $('main').querySelector('[data-deck-back]');
      if (back) {
        back.addEventListener('click', function () {
          S.deckSel = null;
          render();
        });
      }
      var manage = $('main').querySelector('[data-formation-manage]');
      if (manage) {
        manage.addEventListener('click', openFormationManager);
      }
      bindDeckSection([deck]);
    });
  }

  function bindDeckSection(decks) {
    decks.forEach(function (deck) {
      var section = $('main').querySelector('[data-deck="' + deck.deckType + '"]');
      if (!section) { return; }
      var deckType = deck.deckType;
      if (section.getAttribute('data-deck-open')) {
        section.addEventListener('click', function (event) {
          if (event.target.closest('button, input, [data-goto-chara], [data-goto-piece]')) { return; }
          S.deckSel = String(deckType);
          render();
        });
      }
      var formationButton = section.querySelector('[data-deck-formation]');
      if (formationButton) {
        formationButton.addEventListener('click', function () {
          openFormationPicker(deckType);
        });
      }
      var helperButton = section.querySelector('[data-deck-helper]');
      if (helperButton) {
        helperButton.addEventListener('click', function () {
          openHelperPicker(deckType);
        });
      }
      section.querySelectorAll('[data-goto-chara]').forEach(function (tile) {
        tile.addEventListener('click', function () {
          S.tab = 'charas';
          S.charaSel = tile.getAttribute('data-goto-chara');
          S.charaPanel = null;
          S.spiritSel = null;
          renderTabs();
          render();
        });
      });
      section.querySelectorAll('[data-goto-piece]').forEach(function (tile) {
        tile.addEventListener('click', function (event) {
          if (event.target.closest('button')) { return; }
          S.tab = 'pieces';
          S.pieceSel = tile.getAttribute('data-goto-piece');
          renderTabs();
          render();
        });
      });
      section.querySelectorAll('[data-empty-position]').forEach(function (button) {
        button.addEventListener('click', function () {
          var free = (deck.members || []).filter(function (member) { return !member.userCardId; })[0];
          if (!free) { toast('4 个成员位都满了，先移除一个', 'err'); return; }
          openDeckMemberPicker(deckType, free.slot, Number(button.getAttribute('data-empty-position')));
        });
      });
      section.querySelectorAll('[data-deck-member]').forEach(function (button) {
        button.addEventListener('click', function () {
          openDeckMemberPicker(deckType, Number(button.getAttribute('data-deck-member')));
        });
      });
      section.querySelectorAll('[data-deck-member-remove]').forEach(function (button) {
        button.addEventListener('click', function () {
          edit([{ op: 'deck.removeMember', deckType: deckType,
            slot: Number(button.getAttribute('data-deck-member-remove')) }]);
        });
      });
      section.querySelectorAll('[data-deck-swap]').forEach(function (button) {
        button.addEventListener('click', function () {
          var from = button.getAttribute('data-deck-swap');
          openSwapPicker(deckType, from === 'helper' ? 'helper' : Number(from));
        });
      });
      section.querySelectorAll('[data-deck-piece-add]').forEach(function (button) {
        button.addEventListener('click', function () {
          var slotEl = button.closest('[data-member]');
          var member = Number(slotEl.getAttribute('data-member'));
          var used = {};
          slotEl.querySelectorAll('[data-slot]').forEach(function (item) {
            used[Number(item.getAttribute('data-slot'))] = true;
          });
          var free = 0;
          for (var index = 1; index <= 5; index += 1) {
            if (!used[index]) { free = index; break; }
          }
          if (!free) { toast('这个角色 5 个结晶槽都满了', 'err'); return; }
          openDeckPiecePicker(deckType, member, free);
        });
      });
      section.querySelectorAll('[data-deck-piece-remove]').forEach(function (button) {
        button.addEventListener('click', function (event) {
          event.stopPropagation();
          var slotEl = button.closest('[data-member]');
          edit([{ op: 'deck.removePiece', deckType: deckType,
            member: Number(slotEl.getAttribute('data-member')),
            slot: Number(button.getAttribute('data-slot')) }]);
        });
      });
    });
  }

  function openSwapPicker(deckType, from) {
    api('/api/view/decks').then(function (data) {
      var deck = (data.decks || []).filter(function (item) {
        return String(item.deckType) === String(deckType);
      })[0];
      if (!deck) { fail(new Error('找不到该编成')); return; }
      openPicker({
        title: '换位（点九宫格）',
        placeholder: '阵型格子',
        search: false,
        load: function () {
          return Promise.resolve({ rows: [{ html: slotGridHtml(deck, from, false) }], total: 1 });
        },
        meta: function () {
          return '阵型：' + (deck.formationName || deck.formationSheetId);
        },
        render: function (rows) { return (rows[0] && rows[0].html) || ''; },
        bind: function (host) { bindSlotGrid(host, deckType, from); }
      });
    }).catch(fail);
  }

  function openFormationPicker(deckType) {
    var rowsAll = [];
    api('/api/view/formations').then(function (data) {
      rowsAll = (data.rows || []).filter(function (row) { return row.owned; });
      openPicker({
        title: '更换阵型（只列已获取的）',
        placeholder: '搜索阵型名',
        load: function (query) {
          var needle = String(query || '').toLowerCase();
          var rows = rowsAll.filter(function (row) {
            return !needle || String(row.name || '').toLowerCase().indexOf(needle) >= 0
              || String(row.formationSheetId).indexOf(needle) >= 0;
          });
          return Promise.resolve({ rows: rows, total: rows.length });
        },
        meta: function (data2) { return '已获取 ' + data2.total + ' 个阵型'; },
        render: function (rows) {
          var html = '<div class="grid wide">';
          rows.forEach(function (row) {
            html += '<div class="tile"><div class="name">' + esc(row.name) + '</div>'
              + '<div class="id">#' + esc(row.formationSheetId) + ' · 格子 ' + esc((row.slots || []).join('/')) + '</div>'
              + '<div class="small">' + esc(row.description || '') + '</div>'
              + '<div class="row"><button class="mini" data-formation-pick="' + esc(row.formationSheetId) + '">用这个</button></div></div>';
          });
          return html + '</div>';
        },
        bind: function (host) {
          host.querySelectorAll('[data-formation-pick]').forEach(function (button) {
            button.addEventListener('click', function () {
              edit([{ op: 'deck.formation', deckType: deckType,
                formationSheetId: Number(button.getAttribute('data-formation-pick')) }]);
            });
          });
        }
      });
    }).catch(fail);
  }

  function slotGridHtml(deck, currentKey, allowEmpty) {
    var slotSet = {};
    (deck.formationSlots || []).forEach(function (slot) { slotSet[slot] = true; });
    var taken = {};
    (deck.members || []).forEach(function (member) {
      if (member.userCardId && member.position) { taken[member.position] = member; }
    });
    var html = '<div class="slotPicker">';
    POSITION_VISUAL_ORDER.forEach(function (slot) {
      var inPool = slotSet[slot];
      var isHelper = slot === deck.helperPosition;
      var member = taken[slot];
      var key = isHelper ? 'helper' : (member ? String(member.slot) : '');
      var isCurrent = key && String(key) === String(currentKey);
      var buff = (deck.formationSkills || {})[String(slot)];
      var cls = 'slotCell';
      if (buff) { cls += ' effective'; }
      if (!inPool) { cls += ' disabled'; }
      else if (isHelper) { cls += ' helper'; }
      else if (member) { cls += ' occupied'; }
      else { cls += ' free'; }
      if (isCurrent) { cls += ' current'; }
      html += '<div class="' + cls + '"><span class="pos">' + slot + '</span>';
      if (buff) {
        html += '<img class="buffMark" src="' + esc(attrIconUrl(buff.attribute))
          + '" title="' + esc(buff.description || buff.name || '') + '" alt="' + esc(buff.attribute || '') + '">';
      }
      if (isHelper) { html += '<span class="who">支援位</span>'; }
      else if (member) { html += '<span class="who">' + esc(member.name || '') + '</span>'; }
      else if (inPool) { html += '<span class="who">空位</span>'; }
      if (isCurrent) {
        html += '<span class="small">当前位置</span>';
      } else if (inPool && isHelper) {
        html += '<button class="mini" data-slot-swap="helper">换到这里</button>';
      } else if (member) {
        html += '<button class="mini" data-slot-swap="' + esc(member.slot) + '">换到这里</button>';
      } else if (inPool && !isHelper) {
        // 空白格：把当前角色挪过去（结晶与位置一起走）
        html += '<button class="mini" data-slot-move="' + slot + '">移到这里</button>';
      }
      html += '</div>';
    });
    return html + '</div>';
  }

  function bindSlotGrid(host, deckType, fromKey) {
    host.querySelectorAll('[data-slot-move]').forEach(function (button) {
      button.addEventListener('click', function () {
        edit([{ op: 'deck.swap', deckType: deckType, a: fromKey, b: 'position',
          position: Number(button.getAttribute('data-slot-move')) }]);
      });
    });
    host.querySelectorAll('[data-slot-set]').forEach(function (button) {
      button.addEventListener('click', function () {
        edit([{ op: 'deck.helper', deckType: deckType,
          position: Number(button.getAttribute('data-slot-set')) }]);
      });
    });
    host.querySelectorAll('[data-slot-swap]').forEach(function (button) {
      button.addEventListener('click', function () {
        var target = button.getAttribute('data-slot-swap');
        edit([{ op: 'deck.swap', deckType: deckType, a: fromKey,
          b: target === 'helper' ? 'helper' : Number(target) }]);
      });
    });
  }

  function openHelperPicker(deckType) {
    api('/api/view/decks').then(function (data) {
      var deck = (data.decks || []).filter(function (item) {
        return String(item.deckType) === String(deckType);
      })[0];
      if (!deck) { fail(new Error('找不到该编成')); return; }
      openPicker({
        title: '调整支援位（点九宫格）',
        placeholder: '阵型格子',
        search: false,
        load: function () {
          return Promise.resolve({ rows: [{ html: slotGridHtml(deck, 'helper', true) }], total: 1 });
        },
        meta: function () {
          return '阵型：' + (deck.formationName || deck.formationSheetId)
            + ' · 当前支援位：' + (deck.helperPosition || '—');
        },
        render: function (rows) { return (rows[0] && rows[0].html) || ''; },
        bind: function (host) { bindSlotGrid(host, deckType, 'helper'); }
      });
    }).catch(fail);
  }

  function openFormationManager() {
    api('/api/view/formations').then(function (data) {
      var rowsAll = data.rows || [];
      openPicker({
        title: '阵型获取状态',
        placeholder: '搜索阵型名',
        load: function (query) {
          var needle = String(query || '').toLowerCase();
          var rows = rowsAll.filter(function (row) {
            return !needle || String(row.name || '').toLowerCase().indexOf(needle) >= 0;
          });
          return Promise.resolve({ rows: rows, total: rows.length });
        },
        meta: function () { return '已获取 ' + data.ownedCount + ' / ' + data.total; },
        render: function (rows) {
          var html = '<div class="grid wide">';
          rows.forEach(function (row) {
            html += '<div class="tile"><div class="name">' + esc(row.name) + '</div>'
              + '<div class="id">#' + esc(row.formationSheetId) + ' · 格子 ' + esc((row.slots || []).join('/')) + '</div>'
              + '<div class="small">' + esc(row.description || '') + '</div>'
              + '<div class="tags">' + (row.owned ? '<span class="tag ok">已获取</span>'
                : '<span class="tag">未获取</span>')
              + (row.usedBy && row.usedBy.length ? '<span class="tag">' + esc(row.usedBy.join('、')) + '</span>' : '')
              + '</div><div class="row">'
              + (row.owned
                ? '<button class="mini" data-formation-remove="' + esc(row.formationSheetId) + '">取消获取</button>'
                : '<button class="mini" data-formation-add="' + esc(row.formationSheetId) + '">获取</button>')
              + '</div></div>';
          });
          return html + '</div>';
        },
        bind: function (host) {
          host.querySelectorAll('[data-formation-add]').forEach(function (button) {
            button.addEventListener('click', function () {
              edit([{ op: 'formation.add',
                formationSheetId: Number(button.getAttribute('data-formation-add')) }]);
            });
          });
          host.querySelectorAll('[data-formation-remove]').forEach(function (button) {
            button.addEventListener('click', function () {
              edit([{ op: 'formation.remove',
                formationSheetId: Number(button.getAttribute('data-formation-remove')) }]);
            });
          });
        }
      });
    }).catch(fail);
  }

  function openDeckMemberPicker(deckType, slot, position) {
    openPicker({
      title: '选择上阵角色（第 ' + slot + ' 位）',
      placeholder: '搜索角色或卡名',
      pageSize: 200,
      load: function (q, offset, limit) {
        return api('/api/view/charas?limit=' + limit + '&offset=' + offset + '&q=' + encodeURIComponent(q));
      },
      meta: function (data) { return '已拥有 ' + data.total + ' 名'; },
      render: function (rows) {
        var html = '<div class="grid wide">';
        rows.forEach(function (row) {
          html += '<div class="tile">' + thumb(row.icon, row.name, 'icon')
            + '<div class="name">' + esc(row.name) + '</div>'
            + '<div class="id">' + esc(row.cardName) + ' · Lv ' + esc(row.level) + '</div>'
            + '<div class="row"><button class="mini" data-deck-pick="' + esc(row.userCardId) + '">放入</button></div></div>';
        });
        return html + '</div>';
      },
      bind: function (host, rows) {
        host.querySelectorAll('[data-deck-pick]').forEach(function (button) {
          button.addEventListener('click', function () {
            var op = { op: 'deck.member', deckType: deckType, slot: slot,
              userCardId: button.getAttribute('data-deck-pick') };
            if (position) { op.position = Number(position); }
            edit([op]);
          });
        });
      }
    });
  }

  function openDeckPiecePicker(deckType, member, slot) {
    var filter = { rank: '', type: '', limit: '', charaId: '', sort: '', order: 'desc' };
    openPicker({
      title: '给第 ' + member + ' 位（槽 ' + slot + '）选择记忆结晶',
      placeholder: '搜索结晶名称',
      pageSize: 200,
      renderEmpty: true,
      load: function (q, offset, limit) {
        return api('/api/view/pieces?limit=' + limit + '&offset=' + offset + '&q=' + encodeURIComponent(q)
          + '&rank=' + encodeURIComponent(filter.rank)
          + '&type=' + encodeURIComponent(filter.type)
          + '&limitMode=' + encodeURIComponent(filter.limit)
          + '&charaId=' + encodeURIComponent(filter.charaId)
          + '&sort=' + encodeURIComponent(filter.sort)
          + '&order=' + encodeURIComponent(filter.order || 'desc'));
      },
      meta: function (data) { return '已拥有 ' + data.total + ' 枚'; },
      render: function (rows, data) {
        var html = '<div class="toolbar">'
          + '<select data-dp-rank>' + selectOptions(data.ranks || [], filter.rank) + '</select>'
          + '<select data-dp-type>' + selectOptions(data.types || [], filter.type, pieceTypeLabel) + '</select>'
          + '<select data-dp-limit>'
          + '<option value="">限制：全部</option>'
          + '<option value="limited"' + (filter.limit === 'limited' ? ' selected' : '') + '>限制：仅限指定角色</option>'
          + '<option value="free"' + (filter.limit === 'free' ? ' selected' : '') + '>限制：通用</option>'
          + '</select>'
          + '<select data-dp-chara><option value="">角色：全部</option>'
          + (S.charaOptions || []).map(function (row) {
              return '<option value="' + esc(row.charaId) + '"'
                + (String(row.charaId) === String(filter.charaId) ? ' selected' : '') + '>'
                + esc(row.name) + '</option>';
            }).join('')
          + '</select>'
          + pieceSortSelect(filter.sort)
          + pieceOrderSelect(filter.order)
          + '<span class="small">本页 ' + rows.length + ' 枚</span></div>';
        if (!rows.length) { return html + '<div class="empty">没有匹配项</div>'; }
        html += '<div class="grid wide">';
        rows.forEach(function (row) {
          html += '<div class="tile">' + thumb(row.icon, row.name, 'icon')
            + '<div class="name">' + esc(row.name) + '</div>'
            + '<div class="id">#' + esc(row.pieceId) + ' · ' + esc(pieceRankLabel(row.rank)) + ' · '
            + esc(pieceTypeLabel(row.type)) + ' · Lv ' + esc(row.level) + '</div>'
            + '<div class="row"><button class="mini" data-deck-piece="' + esc(row.id) + '">装上</button></div></div>';
        });
        return html + '</div>';
      },
      bind: function (host, rows) {
        var rankSelect = host.querySelector('[data-dp-rank]');
        if (rankSelect) {
          rankSelect.addEventListener('change', function () {
            filter.rank = rankSelect.value;
            if (host._reload) { host._reload(); }
          });
        }
        var typeSelect = host.querySelector('[data-dp-type]');
        if (typeSelect) {
          typeSelect.addEventListener('change', function () {
            filter.type = typeSelect.value;
            if (host._reload) { host._reload(); }
          });
        }
        [['[data-dp-limit]', 'limit'], ['[data-dp-chara]', 'charaId']].forEach(function (pair) {
          var el = host.querySelector(pair[0]);
          if (el) {
            el.addEventListener('change', function () {
              filter[pair[1]] = el.value;
              if (host._reload) { host._reload(); }
            });
          }
        });
        var dpSort = host.querySelector('[data-piece-sort]');
        if (dpSort) {
          dpSort.addEventListener('change', function () {
            filter.sort = dpSort.value;
            if (host._reload) { host._reload(); }
          });
        }
        var dpOrder = host.querySelector('[data-piece-order]');
        if (dpOrder) {
          dpOrder.addEventListener('change', function () {
            filter.order = dpOrder.value;
            if (host._reload) { host._reload(); }
          });
        }
        host.querySelectorAll('[data-deck-piece]').forEach(function (button) {
          button.addEventListener('click', function () {
            edit([{ op: 'deck.piece', deckType: deckType, member: member, slot: slot,
              pieceInstanceId: button.getAttribute('data-deck-piece') }]);
          });
        });
      }
    });
  }

  function closePreview() {
    var node = document.getElementById('previewModal');
    if (node) {
      node.parentNode.removeChild(node); syncDialogLayer();
      if (!focusInView(previewOpener)) { focusInView($('modalClose')); }
      previewOpener = null;
    }
  }

  function openPreview(title, html, trigger) {
    closePreview();
    previewOpener = trigger || document.activeElement;
    var host = document.createElement('div');
    host.id = 'previewModal';
    host.className = 'modal show';
    host.innerHTML = '<div class="panel" role="dialog" aria-modal="true" aria-labelledby="piecePreviewTitle">'
      + '<div class="head"><strong id="piecePreviewTitle">' + esc(title) + '</strong><span class="spacer"></span>'
      + '<button class="ghost mini" data-preview-close>关闭</button></div>'
      + '<div class="body">' + html + '</div></div>';
    document.body.appendChild(host); syncDialogLayer();
    focusInView(host.querySelector('[data-preview-close]'));
    host.addEventListener('click', function (event) {
      if (event.target === host) { closePreview(); }
      else if (event.target.closest('[data-preview-close]')) { closePreview(); }
    });
  }

  function piecePreviewHtml(d) {
    var html = '<div class="previewHead">'
      + '<img class="icon" src="/assets/pieces/' + esc(d.pieceId) + '.png" alt="">'
      + '<div><div class="name">' + esc(d.name || '') + '</div>'
      + '<div class="small">' + esc(pieceTypeLabel(d.type)) + ' · ' + esc(d.rank || '')
      + (d.attribute ? ' · ' + esc(d.attribute) : '') + '</div></div></div>';
    if (d.base) {
      html += '<div class="small">基础：HP ' + fmt(d.base.hp) + ' / 攻 ' + fmt(d.base.attack)
        + ' / 防 ' + fmt(d.base.defense) + '</div>';
    }
    if (d.statsAtMax) {
      html += '<div class="small">满级 Lv' + esc(d.maxLevel) + '：HP ' + fmt(d.statsAtMax.hp)
        + ' / 攻 ' + fmt(d.statsAtMax.attack) + ' / 防 ' + fmt(d.statsAtMax.defense) + '</div>';
    }
    if (d.description) {
      html += '<p class="pieceDesc small">' + esc(nl(d.description)) + '</p>';
    }
    if ((d.limitCharaNames || []).length) {
      html += '<div class="small warn">仅限：' + esc(d.limitCharaNames.join('、')) + '</div>';
    }
    (d.skills || []).forEach(function (skill) {
      html += '<div class="small"><b>' + esc(skill.name || ('技能 ' + skill.skillId)) + '</b> '
        + (skill.intervalTurn ? '<span class="tag">冷却 ' + esc(skill.intervalTurn) + ' 回合</span> ' : '')
        + esc(nl(skill.description)) + '</div>';
    });
    return html;
  }

  function pieceStatsLine(row) {
    return '<div class="small pieceStats">HP ' + fmt(row.hp) + ' · 攻 ' + fmt(row.attack)
      + ' · 防 ' + fmt(row.defense) + '</div>';
  }

  function pieceSkillLine(row) {
    var skill = row.activeSkill;
    if (!skill) { return '<div class="small">（无技能数据）</div>'; }
    // 外面直接显示具体效果（如「攻击力提升[Ⅴ] & 必定眩晕无效」），技能名放到 title
    var text = skill.description || skill.name || ('技能 ' + skill.skillId);
    var tip = [skill.name, skill.description].filter(Boolean).join(' — ');
    if (row.lbCount !== undefined && row.lbCount !== null && Number(row.lbCount) >= 4) {
      tip += '（满破技能）';
    }
    return '<div class="small pieceSkill" title="' + esc(nl(tip)) + '">' + esc(nl(text)) + '</div>';
  }

  function pieceSortSelect(current) {
    return '<select data-piece-sort>'
      + '<option value="">排序：默认</option>'
      + '<option value="level"' + (current === 'level' ? ' selected' : '') + '>排序：等级</option>'
      + '<option value="hp"' + (current === 'hp' ? ' selected' : '') + '>排序：HP</option>'
      + '<option value="attack"' + (current === 'attack' ? ' selected' : '') + '>排序：ATK</option>'
      + '<option value="defense"' + (current === 'defense' ? ' selected' : '') + '>排序：DEF</option>'
      + '</select>';
  }

  function pieceOrderSelect(current) {
    var value = current || 'desc';
    return '<select data-piece-order>'
      + '<option value="desc"' + (value === 'desc' ? ' selected' : '') + '>降序 ↓</option>'
      + '<option value="asc"' + (value === 'asc' ? ' selected' : '') + '>升序 ↑</option>'
      + '</select>';
  }

  function openPiecePicker(characters) {
    characters = characters || { rows: [] };
    var filter = { rank: '', type: '', limit: '', charaId: '', sort: '', order: 'desc',
      keyword: '', statsMode: 'lv1' };
    var offset = 0, limit = 200, criteria = null, ranks = [], types = [];
    function fetch(query) {
      var next = JSON.stringify([query, filter.rank, filter.type, filter.limit, filter.charaId,
        filter.sort, filter.order, filter.keyword]);
      if (next !== criteria) { offset = 0; criteria = next; }
      return api('/api/view/pieces-catalog?limit=' + limit + '&offset=' + offset + '&q=' + encodeURIComponent(query)
        + '&rank=' + encodeURIComponent(filter.rank)
        + '&type=' + encodeURIComponent(filter.type)
        + '&limitMode=' + encodeURIComponent(filter.limit)
        + '&charaId=' + encodeURIComponent(filter.charaId)
        + '&sort=' + encodeURIComponent(filter.sort)
        + '&order=' + encodeURIComponent(filter.order || 'desc')
        + '&keyword=' + encodeURIComponent(filter.keyword));
    }
    openPicker({
      title: '添加记忆结晶',
      placeholder: '搜索结晶名称或 pieceId（留空列出全部已实装）',
      load: fetch,
      renderEmpty: true,
      meta: function (data) { return '匹配 ' + data.total + ' 条'; },
      render: function (rows, data) {
        // Keep the filter choices usable even when a combination has no results.
        (data.ranks || []).forEach(function (v) { if (ranks.indexOf(v) < 0) { ranks.push(v); } });
        (data.types || []).forEach(function (v) { if (types.indexOf(v) < 0) { types.push(v); } });
        var html = '<div class="toolbar"><select data-pick-rank>'
          + selectOptions(ranks, filter.rank) + '</select>'
          + '<select data-pick-type>' + selectOptions(types, filter.type, pieceTypeLabel)
          + '</select>'
          + '<select data-pick-limit>'
          + '<option value="">限制：全部</option>'
          + '<option value="limited"' + (filter.limit === 'limited' ? ' selected' : '') + '>限制：仅限指定角色</option>'
          + '<option value="free"' + (filter.limit === 'free' ? ' selected' : '') + '>限制：通用</option>'
          + '</select>'
          + '<select data-pick-chara><option value="">角色：全部</option>'
          + (characters.rows || []).map(function (row) {
              return '<option value="' + esc(row.charaId) + '"'
                + (String(row.charaId) === String(filter.charaId) ? ' selected' : '') + '>'
                + esc(row.name) + '</option>';
            }).join('')
          + '</select>'
          + pieceSortSelect(filter.sort)
          + pieceOrderSelect(filter.order)
          + '<input type="text" data-pick-keyword placeholder="技能关键词" value="'
          + esc(filter.keyword) + '">'
          + '<button class="mini" type="button" data-pick-keyword-go="1">搜索</button>'
          + '<select data-pick-stats>'
          + '<option value="lv1"' + (filter.statsMode === 'lv1' ? ' selected' : '') + '>数值：1 级</option>'
          + '<option value="max"' + (filter.statsMode === 'max' ? ' selected' : '') + '>数值：满级</option>'
          + '</select>'
          + (characters.partial ? '<span class="small">角色列表未完整载入</span>' : '');
        var pages = Math.ceil(data.total / limit);
        if (pages > 1) {
          html += '<label>页码 <select data-pick-page>';
          for (var p = 0; p < pages; p++) {
            html += '<option value="' + p * limit + '"' + (p * limit === data.offset ? ' selected' : '')
              + '>第 ' + (p + 1) + ' / ' + pages + ' 页</option>';
          }
          html += '</select></label>';
        }
        html += '<span class="small">筛选立即生效</span></div>';
        if (!rows.length) { return html + '<div class="empty">没有匹配项</div>'; }
        html += '<div class="grid wide">';
        rows.forEach(function (row) {
          var stats = (filter.statsMode === 'max' ? row.statsMax : row.statsLv1) || row.statsLv1 || {};
          html += tileHtml(
            thumb(row.icon, row.name, 'icon'),
            row.name,
            '#' + row.pieceId + ' · ' + pieceTypeLabel(row.type) + ' · ' + pieceRankLabel(row.rank),
            row.addable
              ? '<div class="small pieceStats">HP ' + fmt(stats.hp) + ' · 攻 ' + fmt(stats.attack)
                + ' · 防 ' + fmt(stats.defense)
                + (filter.statsMode === 'max' ? '（满级 Lv' + esc(row.maxLevel || '?') + '）' : '（1 级）')
                + '</div>'
                + '<div class="small pieceSkill" title="' + esc(nl(row.activeSkill
                    ? [row.activeSkill.name, row.activeSkill.description].filter(Boolean).join(' — ')
                    : '')) + '">'
                + esc(row.activeSkill
                  ? (row.activeSkill.description || row.activeSkill.name || '')
                  : '（无技能数据）') + '</div>'
                + '<div class="row"><input data-lv type="number" min="1" value="1"><span class="small">lv</span>'
                + '<input data-lb type="number" min="0" max="4" value="0"><span class="small">突</span></div>'
                + '<div class="row"><button class="mini" data-add>添加</button></div>'
              : '<div class="row"><span class="tag warn">缺成长数据</span></div>',
            '<span class="tag">' + esc(row.rank || '') + '</span>'
              + (row.ownedCount
                ? '<span class="tag ok" data-owned-tag="1">已有 ' + row.ownedCount + '</span>'
                : '<span class="tag ok" data-owned-tag="1" hidden>已有 0</span>')
          );
        });
        return html + '</div>';
      },
      bind: function (host, rows) {
        var page = host.querySelector('[data-pick-page]');
        if (page) {
          page.addEventListener('change', function () {
            offset = Number(page.value);
            host._reload();
          });
        }
        [['[data-pick-limit]', 'limit'], ['[data-pick-chara]', 'charaId'],
          ['[data-pick-rank]', 'rank'], ['[data-pick-type]', 'type']].forEach(function (pair) {
          var el = host.querySelector(pair[0]);
          if (el) {
            el.addEventListener('change', function () {
              filter[pair[1]] = el.value;
              if (host._reload) { host._reload(); }
            });
          }
        });
        var sortSelect = host.querySelector('[data-piece-sort]');
        if (sortSelect) {
          sortSelect.addEventListener('change', function () {
            filter.sort = sortSelect.value;
            if (host._reload) { host._reload(); }
          });
        }
        var orderSelect = host.querySelector('[data-piece-order]');
        if (orderSelect) {
          orderSelect.addEventListener('change', function () {
            filter.order = orderSelect.value;
            if (host._reload) { host._reload(); }
          });
        }
        var statsSelect = host.querySelector('[data-pick-stats]');
        if (statsSelect) {
          statsSelect.addEventListener('change', function () {
            filter.statsMode = statsSelect.value;
            if (host._reload) { host._reload(); }
          });
        }
        var keyword = host.querySelector('[data-pick-keyword]');
        if (keyword) {
          keyword.addEventListener('change', function () {
            filter.keyword = keyword.value.trim();
            if (host._reload) { host._reload(); }
          });
          keyword.addEventListener('keydown', function (event) {
            if (event.key === 'Enter') {
              filter.keyword = keyword.value.trim();
              if (host._reload) { host._reload(); }
            }
          });
          // 移动端软键盘没有回车键，靠这个按钮提交
          var keywordGo = host.querySelector('[data-pick-keyword-go]');
          if (keywordGo) {
            keywordGo.addEventListener('click', function () {
              filter.keyword = keyword.value.trim();
              if (host._reload) { host._reload(); }
            });
          }
        }
        host.querySelectorAll('[data-add]').forEach(function (button, index) {
          button.addEventListener('click', function (event) {
            // 不让外层的委托把弹窗关掉：可以连着加同一支结晶的多份。
            event.preventDefault();
            event.stopPropagation();
            var tileEl = button.closest('.tile');
            var level = readInteger(tileEl.querySelector('[data-lv]'));
            if (level === null) { return; }
            var lb = readInteger(tileEl.querySelector('[data-lb]'));
            if (lb === null) { return; }
            var row = rows[index];
            // 记下当前滚动位置，加完之后放回去——弹窗内容会被重画
            var body = $('modalBody');
            var scrollTop = body.scrollTop;
            button.disabled = true;
            button.textContent = '添加中…';

            function restoreButton() {
              button.disabled = false;
              button.textContent = '添加';
              body.scrollTop = scrollTop;
            }

            edit([{ op: 'piece.add', pieceId: row.pieceId, level: level, lbCount: lb }],
              function () {
                // 只更新这一张卡片上的「已有 N」，不整块重画：
                // 列表、筛选、页码、滚动位置全部原样保留，可以接着加下一份。
                var added = (row.ownedCount || 0) + 1;
                row.ownedCount = added;
                var tags = tileEl.querySelector('.tags');
                if (tags) {
                  var existing = tags.querySelector('[data-owned-tag]');
                  if (existing) {
                    existing.textContent = '已有 ' + added;
                    existing.hidden = false;
                  } else {
                    var tag = document.createElement('span');
                    tag.className = 'tag ok';
                    tag.setAttribute('data-owned-tag', '1');
                    tag.textContent = '已有 ' + added;
                    tags.appendChild(tag);
                  }
                }
                restoreButton();
                return Promise.resolve();
              }).then(function () {
                // edit() 在 noop / 失败时会提前返回，按钮不能一直停在「添加中…」
                if (button.disabled) { restoreButton(); }
                return true;
              });
          });
        });
      }
    });
  }

  function openState(tabId, key, fallback) {
    S.open = S.open || {};
    S.open[tabId] = S.open[tabId] || {};
    if (S.open[tabId][key] === undefined) { return fallback ? ' open' : ''; }
    return S.open[tabId][key] ? ' open' : '';
  }

  function bindTree(tabId) {
    $('main').querySelectorAll('details.tree').forEach(function (node) {
      node.addEventListener('toggle', function () {
        S.open = S.open || {};
        S.open[tabId] = S.open[tabId] || {};
        S.open[tabId][node.getAttribute('data-key')] = node.open;
      });
    });
    $('main').querySelectorAll('summary button').forEach(function (button) {
      button.addEventListener('click', function (event) {
        event.preventDefault();
        event.stopPropagation();
      });
    });
  }

  function sectionCountOf(part) {
    var total = 0;
    (part.chapters || []).forEach(function (chapter) { total += (chapter.sections || []).length; });
    return total;
  }

  function renderQuests() {
    var tabId = 'quests';
    var page = pageOf(tabId);
    var url = '/api/view/quests-tree?q=' + encodeURIComponent(page.q || '')
      + (page.only ? '&only=' + page.only : '')
      + (page.catalog ? '&catalog=1' : '');
    return paintCurrent(api(url), function (data) {
      var parts = data.parts || [];
      var html = '<div class="toolbar"><input type="text" data-search placeholder="搜索部、章、话或任务 ID">'
        + '<select data-only><option value="">全部</option><option value="uncleared">未通关</option>'
        + '<option value="cleared">已通关</option></select>'
        + '<button data-clear-all>全部标记通关</button><button data-reset-all>全部标记未通关</button>'
        + '<select data-catalog><option value="0">仅存档收录</option>'
        + '<option value="1">含数据包全量</option></select>'
        + '<span class="spacer"></span><span class="small">' + parts.length + ' 部 / 分类，共 '
        + data.total + ' 个任务（存档 ' + data.storedTotal + ' / 数据包 ' + data.catalogTotal
        + '）</span></div>';
      if (!parts.length) {
        html += '<div class="empty">没有匹配的任务</div>';
      }
      parts.forEach(function (part, partIndex) {
        html += '<details class="tree" data-key="' + esc(part.key) + '"'
          + openState(tabId, part.key, partIndex === 0) + '>'
          + '<summary><b>' + esc(part.label) + '</b> <span class="small">' + part.chapterCount + ' 章 · '
          + sectionCountOf(part) + ' 话 · 已通 ' + part.cleared + ' / ' + part.total + '</span></summary>'
          + '<div class="treeBody">';
        (part.chapters || []).forEach(function (chapter, chapterIndex) {
          html += '<details class="tree level2" data-key="' + esc(chapter.key) + '"'
            + openState(tabId, chapter.key, partIndex === 0 && chapterIndex === 0) + '>'
            + '<summary>' + esc(chapter.label) + ' <span class="small">' + chapter.sectionCount
            + ' 话 · 已通 ' + chapter.cleared + ' / ' + chapter.total + '</span></summary>'
            + '<div class="treeBody">';
          (chapter.sections || []).forEach(function (section) {
            var secKey = chapter.key + '|' + section.sectionId;
            html += '<details class="tree level3" data-key="' + esc(secKey) + '"'
              + openState(tabId, secKey, false) + '>'
              + '<summary>' + esc(section.title || section.sectionId)
              + ' <span class="small">#' + esc(section.sectionId)
              + (section.area ? ' · ' + esc(section.area) : '')
              + ' · 已通 ' + section.cleared + ' / ' + section.total + '</span>'
              + ' <button class="mini" data-sec="' + esc(section.sectionId) + '" data-sec-cleared="1">本话全清</button>'
              + ' <button class="mini" data-sec="' + esc(section.sectionId) + '" data-sec-cleared="0">本话清空</button>'
              + '</summary><div class="treeBody">'
              + '<table><thead><tr><th>任务 ID</th><th>状态</th><th>次数</th><th>任务 1/2/3</th><th></th></tr></thead><tbody>';
            (section.quests || []).forEach(function (quest) {
              html += '<tr><td><b>' + esc(quest.label || ('#' + quest.questBattleId)) + '</b>'
                + ' <span class="small">#' + esc(quest.questBattleId) + '</span></td>'
                + '<td>' + (quest.stored === false
                  ? '<span class="tag">未收录</span>'
                  : quest.cleared ? '<span class="tag ok">已通关</span>' : '<span class="tag">未通关</span>')
                + '</td><td class="num">' + (quest.stored === false ? '—' : fmt(quest.clearCount)) + '</td>'
                + '<td class="small missions">' + (quest.missions || []).map(function (m, mi) {
                  return '<button class="mini" data-quest-mission="' + esc(quest.questBattleId)
                    + '" data-mission-index="' + (mi + 1) + '" data-mission-on="'
                    + (m === 'CLEAR' ? '1' : '0') + '">' + (m === 'CLEAR' ? '✔' : '·') + '</button>';
                }).join('') + '</td>'
                + '<td>' + (quest.stored === false
                  ? '<button class="mini" data-ensure-quest="' + esc(quest.questBattleId) + '">补行</button>'
                  : '<button class="mini" data-quest="' + esc(quest.questBattleId) + '" data-quest-cleared="'
                    + (quest.cleared ? '1' : '0') + '">切换</button>')
                + '</td></tr>';
            });
            html += '</tbody></table></div></details>';
          });
          html += '</div></details>';
        });
        html += '</div></details>';
      });
      $('main').innerHTML = html;
      searchBox(tabId, '搜索任务', render);
      bindTree(tabId);
      var catalogSelect = $('main').querySelector('[data-catalog]');
      catalogSelect.value = page.catalog ? '1' : '0';
      catalogSelect.addEventListener('change', function () {
        page.catalog = catalogSelect.value === '1';
        render();
      });
      $('main').querySelectorAll('[data-ensure-quest]').forEach(function (button) {
        button.addEventListener('click', function () {
          edit([{ op: 'quest.ensure', questBattleId: Number(button.getAttribute('data-ensure-quest')) }]);
        });
      });
      var onlySelect = $('main').querySelector('[data-only]');
      onlySelect.value = page.only || '';
      onlySelect.addEventListener('change', function () {
        page.only = onlySelect.value;
        page.offset = 0;
        render();
      });
      $('main').querySelectorAll('[data-quest]').forEach(function (button) {
        button.addEventListener('click', function () {
          var questId = Number(button.getAttribute('data-quest'));
          var cleared = button.getAttribute('data-quest-cleared') === '1';
          edit([{ op: 'quest.set', questBattleId: questId, cleared: !cleared,
            clearCount: cleared ? 0 : 1 }]);
        });
      });
      $('main').querySelectorAll('[data-quest-mission]').forEach(function (button) {
        button.addEventListener('click', function () {
          edit([{ op: 'quest.mission',
            questBattleId: Number(button.getAttribute('data-quest-mission')),
            index: Number(button.getAttribute('data-mission-index')),
            status: button.getAttribute('data-mission-on') === '1' ? 'NON_CLEAR' : 'CLEAR' }]);
        });
      });
      $('main').querySelectorAll('[data-sec]').forEach(function (button) {
        button.addEventListener('click', function () {
          var sectionId = Number(button.getAttribute('data-sec'));
          var cleared = button.getAttribute('data-sec-cleared') === '1';
          edit([{ op: 'quest.bulk', cleared: cleared, missions: true,
            onlyUncleared: cleared, sectionIds: [sectionId] }]);
        });
      });
      $('main').querySelector('[data-clear-all]').addEventListener('click', function () {
        if (!window.confirm('把全部未通关任务标记为已通关（含任务 1/2/3）？')) { return; }
        edit([{ op: 'quest.bulk', cleared: true, missions: true, onlyUncleared: true }]);
      });
      $('main').querySelector('[data-reset-all]').addEventListener('click', function () {
        if (!window.confirm('把全部任务重置为未通关？')) { return; }
        edit([{ op: 'quest.bulk', cleared: false, missions: true, onlyUncleared: false }]);
      });
    });
  }

  // ------------------------------------------------------------ 小节 / 章节

  function renderSections() {
    var tabId = 'sections';
    var page = pageOf(tabId);
    var url = '/api/view/sections-tree?q=' + encodeURIComponent(page.q || '')
      + (page.catalog ? '&catalog=1' : '');
    return paintCurrent(api(url), function (data) {
      var parts = data.parts || [];
      var html = '<div class="toolbar"><input type="text" data-search placeholder="搜索部、章、区域或小节 ID">'
        + '<button data-unlock>全部设为可玩</button><button data-clear>全部标记已通</button>'
        + '<select data-catalog><option value="0">仅存档收录</option>'
        + '<option value="1">含数据包全量</option></select>'
        + '<span class="spacer"></span><span class="small">' + parts.length + ' 部 / 分类，共 '
        + data.total + ' 个小节（存档 ' + data.storedTotal + ' / 数据包 ' + data.catalogTotal
        + '）</span></div>';
      if (!parts.length) {
        html += '<div class="empty">没有匹配的小节</div>';
      }
      parts.forEach(function (part, partIndex) {
        html += '<details class="tree" data-key="' + esc(part.key) + '"'
          + openState(tabId, part.key, partIndex === 0) + '>'
          + '<summary><b>' + esc(part.label) + '</b> <span class="small">' + part.chapterCount + ' 章 · '
          + sectionCountOf(part) + ' 话 · 已通 ' + part.cleared + ' / ' + part.total + '</span></summary>'
          + '<div class="treeBody">';
        (part.chapters || []).forEach(function (chapter, chapterIndex) {
          html += '<details class="tree level2" data-key="' + esc(chapter.key) + '"'
            + openState(tabId, chapter.key, partIndex === 0 && chapterIndex === 0) + '>'
            + '<summary>' + esc(chapter.label) + ' <span class="small">' + chapter.sectionCount
            + ' 话 · 已通 ' + chapter.cleared + ' / ' + chapter.total + '</span></summary>'
            + '<div class="treeBody"><table><thead><tr><th>小节 ID</th><th>标题</th><th>区域</th>'
            + '<th>类型</th><th>可玩</th><th>已通</th></tr></thead><tbody>';
          (chapter.sections || []).forEach(function (section) {
            html += '<tr><td><b>' + esc(section.title || ('#' + section.sectionId)) + '</b>'
              + ' <span class="small">#' + esc(section.sectionId) + '</span></td><td class="small">'
              + esc(section.area || '') + '</td><td class="small">' + esc(section.questType || '') + '</td><td>'
              + '<button class="mini toggle" data-sec-play="' + esc(section.sectionId) + '" data-on="'
              + (section.canPlay ? '1' : '0') + '">'
              + (section.stored === false ? '补行'
                : section.canPlay ? '可玩' : '锁定') + '</button></td><td>'
              + (section.stored === false
                ? '<button class="mini" data-ensure-section="' + esc(section.sectionId) + '">补行</button>'
                : '<button class="mini toggle" data-sec-clear="' + esc(section.sectionId) + '" data-on="'
                  + (section.cleared ? '1' : '0') + '">' + (section.cleared ? '已通' : '未通') + '</button>')
              + '</td></tr>';
          });
          html += '</tbody></table></div></details>';
        });
        html += '</div></details>';
      });
      $('main').innerHTML = html;
      searchBox(tabId, '搜索小节', render);
      bindTree(tabId);
      $('main').querySelectorAll('[data-sec-play]').forEach(function (button) {
        button.addEventListener('click', function () {
          edit([{ op: 'section.set', sectionId: Number(button.getAttribute('data-sec-play')),
            canPlay: button.getAttribute('data-on') !== '1' }]);
        });
      });
      $('main').querySelectorAll('[data-sec-clear]').forEach(function (button) {
        button.addEventListener('click', function () {
          edit([{ op: 'section.set', sectionId: Number(button.getAttribute('data-sec-clear')),
            cleared: button.getAttribute('data-on') !== '1' }]);
        });
      });
      var catalogSelect = $('main').querySelector('[data-catalog]');
      catalogSelect.value = page.catalog ? '1' : '0';
      catalogSelect.addEventListener('change', function () {
        page.catalog = catalogSelect.value === '1';
        render();
      });
      $('main').querySelectorAll('[data-ensure-section]').forEach(function (button) {
        button.addEventListener('click', function () {
          edit([{ op: 'section.ensure', sectionId: Number(button.getAttribute('data-ensure-section')) }]);
        });
      });
      $('main').querySelector('[data-unlock]').addEventListener('click', function () {
        if (!window.confirm('把全部小节设为可玩？')) { return; }
        edit([{ op: 'section.bulk', canPlay: true }]);
      });
      $('main').querySelector('[data-clear]').addEventListener('click', function () {
        if (!window.confirm('把全部小节标记为已通关？')) { return; }
        edit([{ op: 'section.bulk', canPlay: true, cleared: true }]);
      });
    });
  }

  // 布局照搬游戏分支地图（LostRecordMap.js）：
  //   x = (pointX-1)*66 + 20, y = (pointY-1)*48 + 20
  // 节点落在 66x48 的格子里（比格小一圈，避免相邻重叠），连线走节点中心
  // ---------------------------------------------------------------- 剧情树（统一实现）
  //
  // 主线的章节地图与分支活动的剧情树共用这一套：
  //   节点按格坐标摆（cellW x cellH，节点比格子小一圈，留出间隙）
  //   连线走折线：从源节点底边中点竖出 -> 横到目标列 -> 竖进目标顶边
  //   同一行时从右侧出去、进目标左侧，避免横穿节点
  //
  // 以前的版本主线用直线、格子 66x48 太挤，活动用大卡片又太空，
  // 现在两处都按同一组参数出图。

  var TREE = {
    cellW: 96, cellH: 76,
    nodeW: 88, nodeH: 60,
    padX: 22, padY: 20,
    stub: 14,
  };
  var TREE_OFF_X = (TREE.cellW - TREE.nodeW) / 2;
  var TREE_OFF_Y = (TREE.cellH - TREE.nodeH) / 2;

  function treeLeft(x) { return (x - 1) * TREE.cellW + TREE.padX + TREE_OFF_X; }
  function treeTop(y) { return (y - 1) * TREE.cellH + TREE.padY + TREE_OFF_Y; }
  function treeMidX(x) { return treeLeft(x) + TREE.nodeW / 2; }
  function treeBottom(y) { return treeTop(y) + TREE.nodeH; }

  // 两节点之间的折线路径
  function treeEdgePath(fromX, fromY, toX, toY) {
    var fx = treeLeft(fromX), fy = treeTop(fromY);
    var tx = treeLeft(toX), ty = treeTop(toY);
    if (fy === ty) {
      // 同一行：右侧出、左侧进
      var midY = fy + TREE.nodeH / 2;
      if (tx > fx) {
        return 'M' + (fx + TREE.nodeW) + ' ' + midY + 'L' + tx + ' ' + midY;
      }
      return 'M' + fx + ' ' + midY + 'L' + (tx + TREE.nodeW) + ' ' + midY;
    }
    var down = ty > fy;
    var startY = down ? fy + TREE.nodeH : fy;
    var stubY = down ? startY + TREE.stub : startY - TREE.stub;
    var cx = fx + TREE.nodeW / 2;
    var tcx = tx + TREE.nodeW / 2;
    var endY = down ? ty : ty + TREE.nodeH;
    return 'M' + cx + ' ' + startY
      + 'L' + cx + ' ' + stubY
      + 'L' + tcx + ' ' + stubY
      + 'L' + tcx + ' ' + endY;
  }

  // 通用出图：nodes 需要 {key, x, y, label, sub, state, title, connects(可选)}
  //   state: 'clear' | 'open' | 'locked'
  //   connects: 目标 key 数组（可选，主线从 map.edges 传）
  function treeCanvasHtml(nodes, options) {
    options = options || {};
    if (!nodes || !nodes.length) { return '<p class="small">没有可显示的节点。</p>'; }
    var byKey = {};
    nodes.forEach(function (n) { byKey[String(n.key)] = n; });

    var maxX = 0, maxY = 0;
    nodes.forEach(function (n) {
      maxX = Math.max(maxX, treeLeft(n.x) + TREE.nodeW);
      maxY = Math.max(maxY, treeTop(n.y) + TREE.nodeH);
    });
    maxX += TREE.padX;
    maxY += TREE.padY;

    var edges = '';
    nodes.forEach(function (n) {
      (n.connects || []).forEach(function (key) {
        var to = byKey[String(key)];
        if (!to) { return; }
        edges += '<path d="' + treeEdgePath(n.x, n.y, to.x, to.y) + '"'
          + (n.state === 'clear' && to.state === 'clear' ? ' class="on"' : '')
          + ' fill="none"/>';
      });
    });

    var html = '<div class="treeCanvasWrap"' + (options.host ? ' data-bt-host' : '') + '>'
      + '<div class="treeCanvasScroll"><div class="treeCanvas" style="width:' + maxX
      + 'px;height:' + maxY + 'px">'
      + '<svg class="treeCanvasEdges" width="' + maxX + '" height="' + maxY + '">' + edges + '</svg>';

    nodes.forEach(function (n) {
      var cls = 'treeNode tree-' + n.state;
      if (n.flags) { cls += ' ' + n.flags; }
      html += '<button type="button" class="' + cls + '"'
        + (n.attr || '') + ' title="' + esc(n.title || n.label || '') + '"'
        + ' style="left:' + treeLeft(n.x) + 'px;top:' + treeTop(n.y) + 'px">'
        + '<span class="treeNodeLabel">' + esc(n.label || '') + '</span>'
        + (n.sub ? '<span class="treeNodeSub">' + esc(n.sub) + '</span>' : '')
        + '</button>';
    });
    html += '</div></div></div>';
    return html;
  }

  var MAP_CELL_W = 66, MAP_CELL_H = 48, MAP_PAD = 20, MAP_NODE_W = 60, MAP_NODE_H = 44;
  var MAP_NODE_OFF_X = (MAP_CELL_W - MAP_NODE_W) / 2;
  var MAP_NODE_OFF_Y = (MAP_CELL_H - MAP_NODE_H) / 2;

  function chapterTreeHtml(map) {
    var raw = (map.nodes || []).filter(function (node) { return !node.unplaced; });
    if (!raw.length) { return '<p class="small">这一章没有地图坐标。</p>'; }
    if ((map.bounds || {}).pixel) {
      return '<p class="small">这一章的坐标是像素级的（单人 raid 结构），游戏里不是树状地图，请用下面的小节列表。</p>';
    }
    // 主线：连边来自 map.edges（[from, to] 对）
    var connects = {};
    (map.edges || []).forEach(function (edge) {
      var from = String(edge[0]), to = String(edge[1]);
      (connects[from] = connects[from] || []).push(to);
    });
    var nodes = raw.map(function (node) {
      var sid = String(node.sectionId);
      var done = node.questCleared || 0, total = node.questCount || 0;
      return {
        key: sid,
        x: node.x,
        y: node.y,
        label: node.title || ('#' + sid),
        sub: total ? (done + '/' + total) : '',
        state: node.cleared ? 'clear' : (node.canPlay ? 'open' : 'locked'),
        title: sid + ' · ' + done + '/' + total,
        connects: connects[sid] || [],
        attr: ' data-tree-node="' + esc(sid) + '"',
      };
    });
    return treeCanvasHtml(nodes, {});
  }

  function renderChapterMap() {
    return paintCurrent(api('/api/view/chapter-map?chapterId=' + encodeURIComponent(S.chapterMap)), function (map) {
      var html = '<div class="crumbs"><button class="mini" data-chapter-back>章节一览</button>'
        + '<span>›</span><span class="small">' + esc(map.chapterNoForView || '') + ' '
        + esc(map.title || '') + '</span></div>';
      html += '<section class="panel"><h2>' + esc(map.chapterNoForView || ('章 ' + map.chapterId)) + ' '
        + esc(map.title || '') + ' <span class="tag">' + esc(map.chapterType || '') + '</span>'
        + '<span class="spacer"></span><span class="small">小节 ' + esc(map.nodeCount) + '</span></h2>'
        + '<p class="small">节点位置与连线照搬游戏分支地图（LostRecordMap.js：格 66×48、节点 150×94）。'
        + '点节点进入这一节。</p>'
        + '<p class="small policyNote">本章 ' + esc(map.nodeCount) + ' 节。'
        + '<b>整章通关</b>会把全部小节设为已通关，章节状态由小节自动推出；'
        + '下一章的入口只有在<b>本章真的全部通关</b>后才会打开。</p>'
        + '<div class="row"><button class="mini" data-chapter-clear title="把本章所有小节（含分支）都设为已通关">'
        + (map.hasQuests ? '整章通关（全部）' : '剧情通关（全部）') + '</button></div>'
        + (map.hasQuests ? '' : '<p class="small">这一章没有战斗关卡，通关状态只写小节本身（纯剧情）。</p>')
        + (map.hasLayout
          ? '<div class="treeWrap">' + chapterTreeHtml(map) + '</div>'
          : '<p class="small">这一章是线性结构，没有地图坐标，直接看下面的小节列表。</p>')
        + '</section>';
      html += '<section class="panel"><h2>小节列表</h2><table><thead><tr><th>小节</th><th>标题</th>'
        + '<th>任务</th><th>状态</th><th>前置</th></tr></thead><tbody>';
      (map.nodes || []).forEach(function (node) {
        html += '<tr><td class="num">' + esc(node.sectionId) + '</td><td>' + esc(node.title || '') + '</td>'
          + '<td class="num">' + esc(node.questCleared) + ' / ' + esc(node.questCount) + '</td><td>'
          + (node.cleared ? '<span class="tag ok">已通关</span>'
            : (node.canPlay ? '<span class="tag">已解锁</span>' : '<span class="tag warn">未解锁</span>'))
          + '</td><td class="small">' + esc((node.requires || []).join(' / ') || '—') + '</td>'
          + '<td><button class="mini" data-open-section="' + esc(node.sectionId) + '">进入</button></td></tr>';
      });
      html += '</tbody></table></section>';
      $('main').innerHTML = html;

      var back = $('main').querySelector('[data-chapter-back]');
      back.addEventListener('click', function () {
        S.chapterMap = null;
        render();
      });
      $('main').querySelector('[data-chapter-clear]').addEventListener('click', function () {
        edit([{ op: 'chapter.clear', chapterId: map.chapterId, cleared: true }]);
      });
      $('main').querySelectorAll('[data-tree-node]').forEach(function (node) {
        node.addEventListener('click', function () {
          S.sectionSel = node.getAttribute('data-tree-node');
          render();
        });
      });
      $('main').querySelectorAll('[data-open-section]').forEach(function (button) {
        button.addEventListener('click', function () {
          S.sectionSel = button.getAttribute('data-open-section');
          render();
        });
      });
    });
  }

function renderSectionDetail() {
    return paintCurrent(api('/api/view/section?sectionId=' + encodeURIComponent(S.sectionSel)), function (d) {
      var state = d.cleared ? '已通关' : (d.canPlay ? '已解锁' : '未解锁');
      var html = '<div class="crumbs"><button class="mini" data-section-back>章节</button>'
        + '<span>›</span><span class="small">' + esc(d.title || d.sectionId) + '</span></div>';
      html += '<section class="panel"><h2>' + esc(d.title || ('小节 ' + d.sectionId))
        + ' <span class="tag">' + esc(d.questType || '') + '</span>'
        + '<span class="spacer"></span><span class="small">' + esc(d.sectionId) + '</span></h2>'
        + '<div class="kvList">'
        + '<div class="kv"><span>状态</span><strong>' + esc(state) + '</strong></div>'
        + '<div class="kv"><span>前置小节</span><strong>' + esc((d.requires || []).join(' / ') || '—') + '</strong></div>'
        + '<div class="kv"><span>解锁后开启</span><strong>' + esc((d.unlocks || []).join(' / ') || '—') + '</strong></div>'
        + '</div><div class="row">'
        + '<button class="mini" data-section-unlock title="沿依赖链把必需的前置小节补成通关，不动无关分支">解锁（补前置）</button>'
        + (d.lockable ? '<button class="mini" data-section-lock>锁定（之后全部）</button>'
          : '<span class="small">第一部第一章第一话不可锁定</span>')
        + '<button class="mini" data-section-clear>整话通关</button>'
        + '<button class="mini" data-section-reset>整话回退</button>'
        + '</div></section>';
      var quests = d.quests || [];
      var normal = quests.filter(function (q) { return !q.challenge && (q.questBattleType || 'NORMAL') === 'NORMAL'; });
      var hard = quests.filter(function (q) { return q.challenge; });
      var other = quests.filter(function (q) {
        var t = q.questBattleType || 'NORMAL';
        return t !== 'NORMAL' && t !== 'HARD';
      });
      if (!quests.length) {
        html += '<section class="panel"><h2>剧情</h2>'
          + '<p class="small">这一节是纯剧情，没有战斗关卡；「通关」只写小节自身的 cleared。</p></section>';
      } else {
        var tabs = [{ key: 'normal', label: '普通关卡', rows: normal }];
        if (hard.length) { tabs.push({ key: 'hard', label: '挑战关卡', rows: hard }); }
        if (other.length) { tabs.push({ key: 'other', label: '其他', rows: other }); }
        var active = S.questTab === 'hard' && hard.length ? 'hard'
          : (S.questTab === 'other' && other.length ? 'other' : 'normal');
        var activeRows = (tabs.filter(function (t) { return t.key === active; })[0] || tabs[0]).rows;
        html += '<section class="panel"><h2>战斗（' + esc(quests.length) + '）</h2>'
          + '<div class="row tabs">' + tabs.map(function (t) {
            var done = t.rows.filter(function (q) { return q.cleared; }).length;
            return '<button class="mini' + (t.key === active ? ' on' : '') + '"'
              + ' data-quest-tab="' + esc(t.key) + '">' + esc(t.label)
              + ' <span class="small">' + done + '/' + t.rows.length + '</span></button>';
          }).join('') + '</div>'
          + '<table><thead><tr><th>关卡</th><th>类型</th><th>通关</th><th>星级</th><th>操作</th></tr></thead><tbody>';
        activeRows.forEach(function (quest) {
          var stars = (quest.missions || []).map(function (status, index) {
            return '<button class="mini star' + (status === 'CLEARED' ? ' on' : '') + '"'
              + ' data-mission="' + esc(quest.questBattleId) + '" data-index="' + (index + 1) + '"'
              + ' data-on="' + (status === 'CLEARED' ? '1' : '0') + '" title="'
              + esc(status || '') + '">★</button>';
          }).join('');
          var kind = quest.challenge ? '挑战' : (quest.questBattleType || '普通');
          html += '<tr><td class="num">' + esc(quest.questBattleId) + '</td>'
            + '<td class="small">' + esc(kind)
            + (quest.required ? '' : ' <span class="small">不计通关</span>') + '</td><td>'
            + (quest.cleared ? '<span class="tag ok">已通关</span>' : '<span class="tag">未通关</span>')
            + '</td><td>' + stars + '</td><td>'
            + '<button class="mini" data-quest-toggle="' + esc(quest.questBattleId) + '" data-on="'
            + (quest.cleared ? '1' : '0') + '">' + (quest.cleared ? '回退' : '通关') + '</button>'
            + '</td></tr>';
        });
        html += '</tbody></table><p class="small">'
          + '普通关卡决定这一节的通关；挑战关卡（HARD）是同一关的高难版本，'
          + '单独记录、不参与小节通关判定。点单个战斗的「通关」会自动补三星。'
          + '</p></section>';
      }
      $('main').innerHTML = html;

      $('main').querySelectorAll('[data-quest-tab]').forEach(function (button) {
        button.addEventListener('click', function () {
          S.questTab = button.getAttribute('data-quest-tab');
          render();
        });
      });
      var back = $('main').querySelector('[data-section-back]');
      if (back) {
        back.addEventListener('click', function () {
          S.sectionSel = null;
          S.questTab = 'normal';
          render();
        });
      }
      var unlock = $('main').querySelector('[data-section-unlock]');
      if (unlock) {
        unlock.addEventListener('click', function () {
          edit([{ op: 'story.unlock', sectionId: d.sectionId }]);
        });
      }
      var lock = $('main').querySelector('[data-section-lock]');
      if (lock) {
        lock.addEventListener('click', function () {
          if (!window.confirm('锁定这一节会把它后面的小节一起设为未解锁、未通关，继续？')) { return; }
          edit([{ op: 'story.lock', sectionId: d.sectionId }]);
        });
      }
      var clear = $('main').querySelector('[data-section-clear]');
      if (clear) {
        clear.addEventListener('click', function () {
          edit([{ op: 'section.clear', sectionId: d.sectionId, cleared: true }]);
        });
      }
      var reset = $('main').querySelector('[data-section-reset]');
      if (reset) {
        reset.addEventListener('click', function () {
          edit([{ op: 'section.clear', sectionId: d.sectionId, cleared: false }]);
        });
      }
      $('main').querySelectorAll('[data-quest-toggle]').forEach(function (button) {
        button.addEventListener('click', function () {
          edit([{ op: 'quest.set', questBattleId: Number(button.getAttribute('data-quest-toggle')),
            cleared: button.getAttribute('data-on') !== '1' }]);
        });
      });
      $('main').querySelectorAll('[data-mission]').forEach(function (button) {
        button.addEventListener('click', function () {
          edit([{ op: 'quest.mission', questBattleId: Number(button.getAttribute('data-mission')),
            index: Number(button.getAttribute('data-index')),
            status: button.getAttribute('data-on') === '1' ? 'NON_CLEAR' : 'CLEARED' }]);
        });
      });
    });
  }

  // ------------------------------------------------------------ 活动（剧情 / 战斗完成状态）

  var EVENT_FAMILY_LABELS = {
    'daily-tower': '每日塔', 'training': '养成活动', 'group-battle': '集团战',
    'branch': '分支活动', 'tower': '活动塔', 'witch': '魔女战',
    'arena': '竞技场', 'extermination': '歼灭战', 'museum': '战斗博物馆',
    'scene0': 'scene0 任务', 'puella': 'Puella Historia',
    'puella-pillar': '明日之柱', 'walpurgis': '瓦尔普吉斯', 'story-raid': '剧情 Raid',
    'single-raid': '单人 Raid', 'login-story': '登录剧情',
    'side-story': '支线剧情', 'other': '其他'
  };

  function eventFamilyLabel(key) {
    return EVENT_FAMILY_LABELS[key] || key;
  }

  var MISSION_LABELS = { CLEARED: '达成', NON_CLEAR: '未达成', NONE: '无此条件' };

  var ARENA_LABELS = {
    freeRankArenaPoint: '自由排名积分',
    rankingArenaPoint: '排名赛积分',
    currentFreeRankClassType: '当前段位（只读）',
    currentRankingTotalBattleCount: '排名赛累计场次',
    currentRankMatchTotalBattleCount: '排名赛本期场次',
    numberOfFreeRankConsecutiveWins: '当前连胜',
    numberOfFreeRankTotalWins: '累计胜场',
    remainBattleCountOfRanking: '排名赛剩余场次',
    remainReloadCountOfRanking: '排名赛剩余次数',
    eventArenaMissionPoint: '活动竞技场积分',
    numberOfEventArenaMissionConsecutiveWins: '活动竞技场连胜'
  };

  function eventQuestRow(key, q) {
    var missions = q.missions || [];
    var missionHtml = missions.map(function (m, index) {
      if (!m) { return '<span class="small">—</span>'; }
      var on = m.status === 'CLEARED';
      return '<button class="mini' + (on ? ' on' : '') + '" data-ev-ms="' + q.questBattleId + '"'
        + ' data-ev-ms-key="' + esc(key) + '" data-ev-ms-index="' + (index + 1) + '"'
        + ' title="' + esc(m.text || '') + '">' + esc(MISSION_LABELS[m.status] || m.status) + '</button>';
    }).join(' ');
    var meta = [];
    if (q.note) { meta.push(esc(q.note)); }
    if (q.difficulty) { meta.push('难度 ' + q.difficulty); }
    if (q.boss) { meta.push('Boss'); }
    return '<tr class="' + (q.cleared ? 'doneRow' : '') + '">'
      + '<td><div>' + esc(q.label) + '</div>'
      + '<div class="small">' + esc(q.questBattleId) + (meta.length ? ' · ' + meta.join(' · ') : '') + '</div></td>'
      + '<td>' + (q.cleared ? '<span class="tag ok">已通关</span>' : '<span class="tag">未通关</span>') + '</td>'
      // 当前次数只读，写入框留空
      + '<td><span class="num" data-real>' + esc(q.clearCount) + '</span>'
      + '<input type="number" min="0" max="999999" placeholder="新值" value=""'
      + ' data-ev-count="' + q.questBattleId + '" data-ev-count-key="' + esc(key) + '"></td>'
      + '<td><button class="mini' + (q.rewardDone ? ' on' : '') + '" data-ev-reward="' + q.questBattleId + '"'
      + ' data-ev-reward-key="' + esc(key) + '" data-ev-reward-to="' + (q.rewardDone ? '0' : '1') + '">'
      + (q.rewardDone ? '已领' : '未领') + '</button></td>'
      + '<td class="missions">' + missionHtml + '</td>'
      + '<td>' + '    <button class="mini" data-ev-q="' + q.questBattleId + '" data-ev-q-key="' + esc(key) + '"'
      + ' data-ev-q-to="' + (q.cleared ? '0' : '1') + '">' + (q.cleared ? '标记未通' : '标记通关') + '</button></td></tr>';
  }

  // ---------------------------------------------------------------- 分支活动剧情树
  //
  // 几何与走线照 libmadomagi_native.so 里 BranchFlowView 的实现（capstone 反汇编）：
  //   drawLine(BranchFlowBase* from, BranchFlowBase* to)
  //   先比 y：相同就画一条水平线；不同就画两段——先竖一段固定长度，再横到目标列。
  //   方向用 BranchFlow::Direction（0..3）表达，setLine 按方向把线段拉出来。
  //   线的实际渲染是贴图 be_connector_line(.v) 拉伸，宽度 4，两端各留 4/8 的边距。
  //
  // 常量（0x168e000 页里读出来的原始值）：
  //   176 / 136   节点宽 / 两列间距
  //   73 / -73    竖段起点偏移
  //   88 / -88    横段偏移
  //   53 / -53    短段长度
  // 这里按比例缩到适合网页的尺寸，走线规则保持不变。

  var BT_NODE_W = 132, BT_NODE_H = 92;
  var BT_GAP_X = 34, BT_GAP_Y = 26, BT_PAD = 28;
  var BT_STUB = 16;   // 跨行时先竖直走的一小段

  function btCellW() { return BT_NODE_W + BT_GAP_X; }
  function btCellH() { return BT_NODE_H + BT_GAP_Y; }
  function btLeft(n) { return ((n.x || 1) - 1) * btCellW() + BT_PAD; }
  function btTop(n) { return ((n.y || 1) - 1) * btCellH() + BT_PAD; }

  // 照 drawLine 的分支：同 y 走一条横线，不同 y 走「竖-横」两段。
  function branchEdgePath(from, to) {
    var fx = btLeft(from), fy = btTop(from);
    var tx = btLeft(to), ty = btTop(to);
    var fw = BT_NODE_W, fh = BT_NODE_H;

    if (fy === ty) {
      // 同一行：从右侧出去，进目标左侧（反向则对调）
      if (tx > fx) {
        var y = fy + fh / 2;
        return 'M' + (fx + fw) + ' ' + y + 'L' + tx + ' ' + y;
      }
      var y2 = fy + fh / 2;
      return 'M' + fx + ' ' + y2 + 'L' + (tx + fw) + ' ' + y2;
    }

    // 不同行：先从底边（或顶边）垂直出一小段，再横向，再进目标。
    var down = ty > fy;
    var startY = down ? fy + fh : fy;
    var stubY = down ? startY + BT_STUB : startY - BT_STUB;
    var midX = fx + fw / 2;
    var targetX = tx + fw / 2;
    var endY = down ? ty : ty + fh;
    return 'M' + midX + ' ' + startY
      + 'L' + midX + ' ' + stubY
      + 'L' + targetX + ' ' + stubY
      + 'L' + targetX + ' ' + endY;
  }

  // ---- 局部刷新：只重画剧情树这一块，保留滚动位置与展开状态
  //
  // 整页 render() 会重建 innerHTML，树的滚动位置和 details 的展开状态都会丢。
  // 这里先记下树的 scrollLeft/scrollTop，换完内容再写回去。

  // 分支选择块重画：只换这一块 innerHTML，保留外层的展开状态与滚动位置
  function refreshChoiceBody(holder) {
    if (!holder || !S.eventSel) { return Promise.resolve(); }
    return api('/api/view/event?key=' + encodeURIComponent(S.eventSel)).then(function (d) {
      if (!d.branch) { return; }
      return withLocalKeep(holder, function () {
        holder.innerHTML = branchChoicesBodyHtml(d.branch);
        bindChoiceButtons(d.branch);
        // 重画后要重新挂展开状态监听，否则这一批 details 的 toggle 无人记录
        bindTree('eventChoice');
        return Promise.resolve();
      });
    });
  }

  function bindChoiceButtons(branch) {
    var eventId = branch.eventId;
    $('main').querySelectorAll('[data-bt-choice]').forEach(function (b) {
      if (b.dataset.bound) { return; }
      b.dataset.bound = '1';
      b.addEventListener('click', function () {
        var holder = b.closest('[data-ev-choice-body]');
        edit([{ op: 'branch.choice', eventId: eventId,
                alternativeId: Number(b.getAttribute('data-bt-choice')),
                cleared: b.getAttribute('data-bt-value') === '1' }],
             function () { return refreshChoiceBody(holder); });
      });
    });
  }

  function refreshEventTree() {
    var scroller = $('main').querySelector('.lr-map-scroll');
    var scrollLeft = scroller ? scroller.scrollLeft : 0;
    var scrollTop = scroller ? scroller.scrollTop : 0;
    var sideScroll = 0;
    var side = $('main').querySelector('.btSplitSide');
    if (side) { sideScroll = side.scrollTop; }
    var keepPoint = S.branchPoint;

    return api('/api/view/event?key=' + encodeURIComponent(S.eventSel)).then(function (d) {
      if (!d.branch) { return; }
      var host = $('main').querySelector('[data-bt-host]');
      if (host) {
        var treeOnly = { branch: d.branch };
        host.innerHTML = branchTreeHtml(d.branch, S.branchPart);
        bindBranchTreeNodes(d.branch);
      }
      // 侧栏跟着更新（条件可能变了）
      var sideHost = $('main').querySelector('[data-bt-side]');
      if (sideHost) {
        sideHost.innerHTML = keepPoint ? branchPointHtml(d.branch, keepPoint) : '';
        bindBranchSideButtons(d.branch);
      }
      // 还原滚动
      var newScroller = $('main').querySelector('.lr-map-scroll');
      if (newScroller) {
        newScroller.scrollLeft = scrollLeft;
        newScroller.scrollTop = scrollTop;
      }
      var newSide = $('main').querySelector('.btSplitSide');
      if (newSide) { newSide.scrollTop = sideScroll; }
    });
  }

  // 树上的节点点击（局部刷新后要重新绑）
  function bindBranchTreeNodes(branch) {
    $('main').querySelectorAll('[data-bt-node]').forEach(function (g) {
      if (g.dataset.bound) { return; }
      g.dataset.bound = '1';
      g.addEventListener('click', function () {
        S.branchPoint = Number(g.getAttribute('data-bt-node'));
        var side = $('main').querySelector('[data-bt-side]');
        if (side) {
          side.innerHTML = branchPointHtml(branch, S.branchPoint);
          bindBranchSideButtons(branch);
        }
      });
    });
  }

  // 侧栏里的按钮（局部刷新后要重新绑）
  function bindBranchSideButtons(branch) {
    $('main').querySelectorAll('[data-bt-quest]').forEach(function (b) {
      if (b.dataset.bound) { return; }
      b.dataset.bound = '1';
      b.addEventListener('click', function () {
        edit([{ op: 'branch.quest',
                questBattleId: Number(b.getAttribute('data-bt-quest')),
                cleared: b.getAttribute('data-bt-value') === '1' }],
             function () { return refreshEventTree(); });
      });
    });
    $('main').querySelectorAll('[data-bt-close]').forEach(function (b) {
      if (b.dataset.bound) { return; }
      b.dataset.bound = '1';
      b.addEventListener('click', function () {
        S.branchPoint = null;
        var side = $('main').querySelector('[data-bt-side]');
        if (side) { side.innerHTML = ''; }
      });
    });
  }

  function activityItemsHtml(items) {
    if (!items || !items.length) {
      return '<section class="panel"><h2>活动道具</h2>'
        + '<p class="small">这个活动在数据里没有关联道具。</p></section>';
    }
    var html = '<section class="panel"><h2>活动道具 <span class="tag">'
      + items.length + ' 种</span></h2>'
      + '<p class="small">改数量即时生效。活动道具通常是兑换券、奖章、钥匙与角色碎片，'
      + '既是活动门票也是兑换素材。</p>'
      + '<table class="miniTable"><thead><tr><th>道具</th><th>分类</th>'
      + '<th>说明</th><th>当前持有</th></tr></thead><tbody>';
    items.forEach(function (item) {
      var icon = item.icon
        ? '<img class="itemIcon" src="' + esc(item.icon) + '" alt="">'
        : '<span class="itemIcon itemIconNone" title="游戏数据里没有这张图"></span>';
      html += '<tr><td><div class="itemCell">' + icon
        + '<span>' + esc(item.name || item.itemId) + '</span></div></td>'
        + '<td class="small">' + esc(item.family || '—') + '</td>'
        + '<td class="small">' + esc(item.desc || '—') + '</td>'
        + '<td><span class="num" data-real>' + fmt(item.have) + '</span>'
        + '<input class="num" type="number" min="0" placeholder="新值" value=""'
        + ' data-ai-item="' + esc(item.itemId) + '">'
        + ' <button class="mini" type="button" data-ai-item-save="'
        + esc(item.itemId) + '">写入</button>'
        + ' <span class="small">' + esc(item.unit || '') + '</span></td></tr>';
    });
    return html + '</tbody></table></section>';
  }

  function branchTreeHtml(branch, partNo) {
    if (!branch || !branch.points) { return ''; }
    var all = Object.keys(branch.points).map(function (k) { return branch.points[k]; });
    var nodes = (partNo == null) ? all
      : all.filter(function (n) { return n.partNo === partNo; });
    if (!nodes.length) { nodes = all; }
    if (!nodes.length) { return '<p class="small">这个活动没有剧情节点。</p>'; }

    var byPoint = {};
    nodes.forEach(function (n) { if (n.pointId != null) { byPoint[n.pointId] = n; } });

    var items = nodes.map(function (n) {
      var kinds = {};
      (n.requirements || []).forEach(function (r) { kinds[r.kind] = true; });
      var flags = [];
      if (kinds.alternative) { flags.push('tree-need-choice'); }
      if (kinds.item) { flags.push('tree-need-item'); }
      if (n.branch) { flags.push('tree-branch'); }
      if (n.hidden) { flags.push('tree-hidden'); }
      var connects = [];
      (n.connects || []).forEach(function (pid) {
        var to = byPoint[pid];
        if (to) { connects.push(String(to.questBattleId)); }
      });
      return {
        key: String(n.questBattleId),
        x: n.x, y: n.y,
        label: n.storyTitle || n.sectionTitle || ('#' + n.questBattleId),
        sub: n.title || '',
        state: n.cleared ? 'clear' : (n.open ? 'open' : 'locked'),
        title: branchNodeTitle(n),
        connects: connects,
        flags: flags.join(' '),
        attr: ' data-bt-node="' + esc(n.questBattleId) + '"',
      };
    });

    var html = treeCanvasHtml(items, { host: true });
    html += '<div class="branchLegend small">'
      + '<span><i class="btSwatch bt-sw-clear"></i>已通关</span>'
      + '<span><i class="btSwatch bt-sw-new"></i>可打</span>'
      + '<span><i class="btSwatch bt-sw-locked"></i>未解锁</span>'
      + '<span><i class="btSwatch bt-sw-branch"></i>分支选择点</span>'
      + '<span><i class="btSwatch bt-sw-hidden"></i>隐藏节点</span>'
      + '<span><b class="btTag btTagChoice">选</b>需选分支</span>'
      + '<span><b class="btTag btTagItem">道</b>需道具</span>'
      + '<span><i class="btEdgeSample"></i>前置连线</span>'
      + '</div>';
    return html;
  }

  function branchNodeTitle(n) {
    var parts = [];
    parts.push((n.storyTitle || n.sectionTitle || '') + (n.title ? ' ' + n.title : '') + ' (#' + n.questBattleId + ')');
    parts.push(n.cleared ? '已通关' : (n.open ? '可打' : '未解锁'));
    if (n.choices && n.choices.length) {
      parts.push('选项：' + n.choices.map(function (c) {
        return c.alternativeId + '. ' + (c.text || '—');
      }).join(' / '));
    }
    if (n.missing && n.missing.length) {
      parts.push('缺：' + n.missing.map(function (m) { return m.text; }).join('；'));
    }
    return parts.join('\n');
  }

  // ---- 登录剧情：进度就是 userQuestAdventureList 里 adventureId 行的有无
  function adventureListHtml(d) {
    var seen = d.adventures.filter(function (a) { return a.present; }).length;
    var html = '<section class="panel"><h2>剧情进度 <span class="small">'
      + seen + ' / ' + d.adventures.length + '</span></h2>'
      + '<p class="small">每一话在存档里对应的是一条观看记录：有记录就是看过，'
      + '没有就是没看过。标记为「未看」会删掉那条记录。</p>'
      + '<div class="row">'
      + '<button class="mini" data-adv-all="1">全部标记已看</button>'
      + '<button class="mini" data-adv-all="0">全部标记未看</button>'
      + '</div>'
      + '<table class="miniTable"><thead><tr>'
      + '<th>话</th><th>记录</th><th>状态</th><th>操作</th></tr></thead><tbody>';
    d.adventures.forEach(function (a) {
      html += '<tr class="' + (a.present ? 'doneRow' : '') + '">'
        + '<td><b>' + esc(a.title || ('#' + a.index)) + '</b>'
        + '<div class="small">' + esc(a.adventureId) + '</div></td>'
        + '<td class="small">' + (a.present
          ? (a.skipped ? '已跳过' : '已看完') : '无记录') + '</td>'
        + '<td>' + (a.present ? '<span class="tag ok">已看</span>'
          : '<span class="tag">未看</span>') + '</td>'
        + '<td><button class="mini" data-adv="' + esc(a.adventureId) + '"'
        + ' data-adv-to="' + (a.present ? '0' : '1') + '">'
        + (a.present ? '标记未看' : '标记已看') + '</button></td></tr>';
    });
    return html + '</tbody></table></section>';
  }

  // ---- 心魔战（GROUPBATTLE）
  // 规则全部来自 offline/src/group-battle.js：段位由 GP 阈值反推、勋章由单日
  // 最高伤害反推、Boss 每击破一次换下一形态。界面按同一套口径显示，
  // 所以改完 GP 段位会自己动，不需要（也不允许）单独改段位。
  var HEART_ATTR = { FIRE: '火', WATER: '水', TIMBER: '木', LIGHT: '光',
                     DARK: '暗', VOID: '无', ALL: '全' };

  function heartAttrLabel(key) { return HEART_ATTR[key] || key || '—'; }

  function heartBossHtml(boss, battle) {
    if (!boss) { return ''; }
    var pct = boss.maxHp ? Math.round(boss.currentHp * 1000 / boss.maxHp) / 10 : 0;
    return '<div class="heartBoss">'
      + '<div class="heartBoss-name">' + esc(boss.name || '—')
      + ' <span class="tag">' + esc(heartAttrLabel(boss.attribute)) + '</span>'
      + ' <span class="tag">Lv ' + esc(boss.level) + '</span></div>'
      + '<div class="heartBoss-hp"><div class="heartBoss-bar" style="width:'
      + Math.max(0, Math.min(100, pct)) + '%"></div></div>'
      + '<div class="small">HP ' + fmt(boss.currentHp) + ' / ' + fmt(boss.maxHp)
      + '（' + pct + '%） · 已击破 ' + esc(boss.defeated) + ' 次'
      + (battle && battle.bossHpIncrement
        ? ' · 每击破一次上限 +' + fmt(battle.bossHpIncrement) : '')
      + '</div></div>';
  }

  function heartStateHtml(heart) {
    if (!heart) { return ''; }
    var battle = heart.battle || {};
    var m = heart.member || {};

    if (!heart.joined) {
      return '<h3>活动进度</h3>'
        + '<p class="small">这份存档没有参加这一期，游戏里也没有建立组记录，'
        + '所以没有可改的进度。先开游戏参加一次再来。</p>';
    }

    var html = '<h3>活动进度</h3><div class="kvList">'
      + '<div class="kv"><span>段位</span><strong>' + esc(heart.grade || '—')
      + '</strong></div>'
      + '<div class="kv"><span>勋章</span><strong>' + esc(heart.emblem || '—')
      + '</strong></div>'
      + '<div class="kv"><span>累计 GP</span><strong>' + fmt(m.totalGp)
      + '</strong></div>'
      + '<div class="kv"><span>今日伤害</span><strong>' + fmt(heart.dailyDamage)
      + '</strong></div>'
      + '</div>';

    html += heartBossHtml(heart.boss, battle);

    // 段位阶梯：当前段位高亮，下一档写清还差多少 GP
    var ladder = battle.gradeLadder || [];
    if (ladder.length) {
      html += '<div class="heartLadder">'
        + ladder.map(function (step) {
            var on = step.grade === heart.grade;
            var passed = (m.totalGp || 0) >= (step.gp || 0);
            return '<span class="heartStep' + (on ? ' on' : (passed ? ' passed' : ''))
              + '">' + esc(step.grade) + '<b>' + fmt(step.gp) + '</b></span>';
          }).join('') + '</div>';
      if (heart.nextGradeGp != null) {
        html += '<p class="small">下一档还差 '
          + fmt(Math.max(0, heart.nextGradeGp - (m.totalGp || 0))) + ' GP。</p>';
      }
    }
    var emblems = battle.emblemLadder || [];
    if (emblems.length) {
      html += '<div class="heartLadder">'
        + emblems.map(function (step) {
            var on = step.emblem === heart.emblem;
            var passed = (m.maxDailyDamage || 0) >= (step.damage || 0);
            return '<span class="heartStep' + (on ? ' on' : (passed ? ' passed' : ''))
              + '">' + esc(step.emblem) + '<b>' + fmt(step.damage) + '</b></span>';
          }).join('') + '</div>';
    }

    // 可改字段：只放引擎读的进度量，段位 / 勋章由它推算
    var FIELDS = [
      { key: 'totalGp', label: '累计 GP' },
      { key: 'totalDamage', label: '累计伤害' },
      { key: 'maxDailyDamage', label: '单日最高伤害' },
      { key: 'lastDamage', label: '最近一场伤害' },
      { key: 'maxDamage', label: '单场最高伤害' },
      { key: 'remainBattleCount', label: '今日剩余场次' },
      { key: 'takeOverMp', label: '下场继承 MP' },
      { key: 'takeOverChargeCount', label: '下场继承充能' },
      { key: 'totalBattleCount', label: '累计战斗次数' },
      { key: 'maxUseMagiaCount', label: '单场最多 Magia' },
      { key: 'maxUseDoppelCount', label: '单场最多 Doppel' }
    ];
    // 真实值与输入框分开：左边只读显示存档现值，右边留空等用户填。
    // 合在一个框里时，输入缓存会把服务端刚写入的新值顶掉。
    html += '<table class="miniTable"><thead><tr>'
      + '<th>字段</th><th>当前值</th><th>写入</th></tr></thead><tbody>';
    FIELDS.forEach(function (f) {
      html += '<tr><td>' + esc(f.label) + '</td>'
        + '<td class="num">' + fmt(m[f.key]) + '</td>'
        + '<td><input type="number" min="0" placeholder="新值" value=""'
        + ' data-heart-field="' + f.key + '"> '
        + '<button class="mini" data-heart-save="' + f.key + '">写入</button></td></tr>';
    });
    html += '</tbody></table>';

    html += '<div class="row">'
      + '<button class="mini" data-heart-quick="max">按上限填满</button>'
      + '<button class="mini" data-heart-quick="zero">清零</button>'
      + '</div>';

    return html;
  }


  // 分支选择：按剧情节点分组，每组是一处做选择的地方。
  // 一个 storyId 对应剧情里的一次选择，选项编号在各组之间是连续的但含义独立。
  function branchChoicesHtml(branch) {
    if (!branch) { return ''; }
    var groupCount = 0;    var seenKey = {};    Object.keys(branch.points).forEach(function (k) {      var n = branch.points[k];      if (!n.choices || !n.choices.length) { return; }      var key = n.storyId || ('q' + n.questBattleId);      if (seenKey[key]) { return; }      seenKey[key] = 1;      groupCount += 1;    });    if (!groupCount) {      return '<section class="panel"><h2>分支选择</h2>'        + '<p class="small">这个活动没有选项分支，它的门控是道具与前置关卡。</p></section>';
    }

    var html = '<section class="panel"><h2>分支选择 <span class="tag">'
      + groupCount + ' 处</span></h2>'
      + '<p class="small">每一处选择对应剧情里的一个分歧点。游戏里选定后可以花道具重选，'
      + '所以历史选择会保留——一处选择过的选项都算数。</p>'
      + '<div data-ev-choice-body>' + branchChoicesBodyHtml(branch) + '</div>';
    return html + '</section>';
  }

  // 只有数据体，局部刷新用
  function branchChoicesBodyHtml(branch) {
    var groups = [];
    var byStory = {};
    Object.keys(branch.points).forEach(function (k) {
      var n = branch.points[k];
      if (!n.choices || !n.choices.length) { return; }
      var key = n.storyId || ('q' + n.questBattleId);
      if (!byStory[key]) {
        byStory[key] = { key: key, storyId: n.storyId, storyTitle: n.storyTitle,
          questBattleId: n.questBattleId, partNo: n.partNo, title: n.title,
          choices: [], chosen: [] };
        groups.push(byStory[key]);
      }
      var grp = byStory[key];
      n.choices.forEach(function (c) {
        if (!grp.choices.some(function (x) { return x.id === c.alternativeId; })) {
          grp.choices.push({ id: c.alternativeId, text: c.text });
        }
        if ((branch.alternatives[String(c.alternativeId)] || 0) > 0
            && grp.chosen.indexOf(c.alternativeId) < 0) {
          grp.chosen.push(c.alternativeId);
        }
      });
    });
    groups.sort(function (a, b) {
      return (a.partNo || 0) - (b.partNo || 0)
        || (a.choices[0] ? a.choices[0].id : 0) - (b.choices[0] ? b.choices[0].id : 0);
    });
    var html = '';
    groups.forEach(function (g, index) {
      var label = (g.storyTitle ? g.storyTitle + ' · ' : '') + (g.title || '');
      // data-key 与 openState 的 key 必须完全一致，否则 bindTree 记的和读的对不上
      var groupKey = 'btChoice' + g.key;
      // 默认全部收起：展开状态交给用户决定并记住，
      // 不按位置给谁开绿灯（否则「第一组展开」会一直被当成默认）。
      html += '<details class="tree" data-key="' + esc(groupKey) + '"'
        + openState('eventChoice', groupKey, false) + '>'
        + '<summary><b>' + esc(label || ('#' + g.questBattleId)) + '</b> '
        + '<span class="small">选项 ' + g.choices.length
        + (g.chosen.length ? ' · 已选 ' + g.chosen.length : ' · 未选')
        + ' · 节点 #' + esc(g.questBattleId)
        + (g.partNo ? ' · 第 ' + g.partNo + ' 部' : '') + '</span></summary>'
        + '<div class="treeBody"><table class="miniTable"><thead><tr>'
        + '<th>编号</th><th>选项内容</th><th>状态</th><th>操作</th>'
        + '</tr></thead><tbody>';
      g.choices.forEach(function (c) {
        var on = (branch.alternatives[String(c.id)] || 0) > 0;
        html += '<tr><td class="num">' + c.id + '</td>'
          + '<td>' + esc(c.text || '（剧情脚本里没有这条选项的文本）') + '</td>'
          + '<td>' + (on ? '<span class="tag ok">已选</span>'
                         : '<span class="tag">未选</span>') + '</td>'
          + '<td><button class="mini" data-bt-choice="' + c.id + '" data-bt-value="1"'
          + (on ? ' disabled' : '') + '>选中</button> '
          + '<button class="mini" data-bt-choice="' + c.id + '" data-bt-value="0"'
          + (on ? '' : ' disabled') + '>撤销</button></td></tr>';
      });
      html += '</tbody></table></div></details>';
    });
    return html + '</section>';
  }

  function branchItemsHtml(branch) {
    if (!branch || !branch.items || !branch.items.length) { return ''; }
    var html = '<section class="panel"><h2>活动道具 <span class="tag">'
      + branch.items.length + ' 种</span></h2>'
      + '<p class="small">分部解锁道具与重打消耗的角色碎片。改数量即时生效，'
      + '道具不足时相关节点会重新上锁。</p>'
      + '<table class="miniTable"><thead><tr><th>道具</th><th>用途</th>'
      + '<th>说明</th><th>参考</th><th>当前持有</th></tr></thead><tbody>';
    branch.items.forEach(function (item) {
      var icon = item.icon
        ? '<img class="itemIcon" src="' + esc(item.icon) + '" alt="">'
        : '<span class="itemIcon itemIconNone"></span>';
      html += '<tr><td><div class="itemCell">' + icon
        + '<span>' + esc(item.name || item.itemId) + '</span></div></td>'
        + '<td class="small">' + (item.use === 'part' ? '分部解锁' : '重打消耗') + '</td>'
        + '<td class="small">' + esc(item.desc || '—') + '</td>'
        + '<td class="num small">' + esc(item.quantity == null ? '—' : item.quantity) + '</td>'
        + '<td><span class="num" data-real>' + fmt(item.have) + '</span>'
        + '<input class="num" type="number" min="0" placeholder="新值" value=""'
        + ' data-bt-item="' + esc(item.itemId) + '">'
        + ' <button class="mini" type="button" data-bt-item-save="'
        + esc(item.itemId) + '">写入</button>'
        + ' <span class="small">' + esc(item.unit || '') + '</span></td></tr>';
    });
    return html + '</tbody></table></section>';
  }

  function branchPointHtml(branch, questId) {
    var n = branch.points[String(questId)];
    if (!n) { return ''; }
    var statusText = n.cleared ? '已通关' : n.open ? '可打' : '未解锁';
    var html = '<div class="btSide-head">'
      + '<div class="btSide-title">' + esc(n.storyTitle || n.sectionTitle || ('#' + n.questBattleId)) + '</div>'
      + '<div class="btSide-sub">' + esc(n.title || '') + ' <span class="tag">#' + n.questBattleId + '</span></div>'
      + '<div class="btSide-state ' + (n.cleared ? 'is-clear' : n.open ? 'is-open' : 'is-locked') + '">'
      + esc(statusText) + '</div></div>';

    if (n.choices && n.choices.length) {
      html += '<div class="btSide-block"><div class="btSide-label">这里的选项</div>';
      n.choices.forEach(function (c) {
        var on = (branch.alternatives[String(c.alternativeId)] || 0) > 0;
        html += '<div class="btChoiceItem' + (on ? ' on' : '') + '">'
          + '<span class="btChoiceNo">' + c.alternativeId + '</span>'
          + '<span class="btChoiceText">' + esc(c.text || '（无文本）') + '</span>'
          + (on ? '<span class="tag ok">已选</span>' : '')
          + '</div>';
      });
      html += '</div>';
    }

    if (n.conditionTexts && n.conditionTexts.length) {
      html += '<div class="btSide-block"><div class="btSide-label">游戏内条件说明</div>'
        + '<ul class="btCondList">' + n.conditionTexts.map(function (t) {
            return '<li>' + esc(t) + '</li>';
          }).join('') + '</ul></div>';
    }

    if (n.requirements && n.requirements.length) {
      html += '<div class="btSide-block"><div class="btSide-label">解锁条件</div>';
      n.requirements.forEach(function (r) {
        html += '<div class="btReqRow' + (r.ok ? ' ok' : '') + '">'
          + '<span class="btReqIcon">' + (r.ok ? '✓' : '✗') + '</span>'
          + '<span class="btReqText">' + esc(r.text) + '</span>'
          + '</div>';
      });
      html += '</div>';
    } else {
      html += '<div class="btSide-block"><div class="btSide-label">解锁条件</div>'
        + '<div class="btReqRow ok"><span class="btReqIcon">✓</span>'
        + '<span class="btReqText">没有前置条件</span></div></div>';
    }

    if (n.replay) {
      html += '<div class="btSide-block"><div class="btSide-label">重打消耗</div>'
        + '<div class="btReqText">' + esc(n.replay.itemId || '') + ' ×'
        + esc(n.replay.quantity == null ? '?' : n.replay.quantity) + '</div></div>';
    }

    html += '<div class="btSide-actions">'
      + '<button class="mini" data-bt-quest="' + n.questBattleId + '" data-bt-value="1"'
      + (n.open || n.cleared ? '' : ' disabled') + '>设为通关</button>'
      + '<button class="mini" data-bt-quest="' + n.questBattleId + '" data-bt-value="0"'
      + (n.cleared ? '' : ' disabled') + '>回退</button>'
      + '<button class="mini" data-bt-close>关闭</button>'
      + '</div>';
    html += '<p class="small btSide-note">通关会连带把这一话之前的依赖一起补齐；'
      + '门控不满足时按钮不可用，具体缺什么写在上面的条件里。</p>';
    return html;
  }

  function branchKindLabel(kind) {
    if (kind === 'quest') { return '通关前置'; }
    if (kind === 'item') { return '持有道具'; }
    if (kind === 'alternative') { return '选择分支'; }
    return kind;
  }

  // ---- 分支活动标签页
  function btTab(key, label, current) {
    return '<button class="mini' + (key === current ? ' on' : '') + '" data-ev-tab="'
      + key + '">' + esc(label) + '</button>';
  }

  function branchAltIndex(branch) {
    var byAlt = {};
    Object.keys(branch.points).forEach(function (k) {
      (branch.points[k].choices || []).forEach(function (c) {
        byAlt[c.alternativeId] = true;
      });
    });
    return byAlt;
  }

  // 关卡与剧情小节合成一页：一个小节就是一个剧情节点，它下面的关卡是实际进度。
  // 非分支活动没有剧情树，靠这一页管理。
  function eventQuestSectionHtml(key, sections, quests, extraHtml) {
    if (!quests || !quests.length) {
      return '<section class="panel"><h2>关卡与剧情</h2>'
        + '<p class="small">这个活动没有战斗关卡。</p>'
        + (extraHtml || '') + '</section>';
    }
    var bySection = {};
    (sections || []).forEach(function (s) { bySection[s.sectionId] = s; });
    var grouped = {};
    var order = [];
    quests.forEach(function (q) {
      var sid = q.sectionId == null ? 'none' : String(q.sectionId);
      if (!grouped[sid]) { grouped[sid] = []; order.push(sid); }
      grouped[sid].push(q);
    });

    var html = '<section class="panel"><h2>关卡与剧情 <span class="small">'
      + quests.length + ' 关 / ' + (sections || []).length + ' 小节</span></h2>'
      + '<p class="small">每个小节对应剧情里的一个节点，它下面的关卡就是这一段的进度。</p>';

    order.forEach(function (sid, index) {
      var rows = grouped[sid];
      var sec = bySection[sid] || {};
      var doneCount = rows.filter(function (q) { return q.cleared; }).length;
      var title = sec.label || rows[0].label || ('#' + sid);
      // data-key 与 openState 必须用同一个键，否则 bindTree 写进去的状态永远读不到
      // （原来是 data-key="evSec<sid>" 写、openState('eventQuest', sid) 读，永远不匹配）。
      html += '<details class="tree" data-key="evSec' + esc(sid) + '"'
        + openState('eventQuest', 'evSec' + sid, false) + '>'
        + '<summary><b>' + esc(title) + '</b> '
        + '<span class="small">' + (sec.group ? esc(sec.group) + ' · ' : '')
        + '关卡 ' + doneCount + '/' + rows.length
        + (sec.cleared ? ' · 小节已通' : '')
        + '</span>'
        + (sec.sectionId != null
          ? ' <button class="mini" data-ev-sec="' + sec.sectionId
            + '" data-ev-sec-key="' + esc(key) + '" data-ev-sec-to="'
            + (sec.cleared ? '0' : '1') + '">'
            + (sec.cleared ? '本段清空' : '本段全通') + '</button>'
          : '')
        + '</summary><div class="treeBody">'
        + eventQuestTable(key, rows) + '</div></details>';
    });
    return html + (extraHtml || '') + '</section>';
  }

  function eventQuestTable(key, quests) {
    if (!quests || !quests.length) { return '<p class="small">没有战斗关卡。</p>'; }
    return '<table class="miniTable"><thead><tr><th>战斗</th><th>状态</th>'
      + '<th>通关次数</th><th>首通奖励</th><th>任务条件</th><th>操作</th></tr></thead><tbody>'
      + quests.map(function (q) { return eventQuestRow(key, q); }).join('')
      + '</tbody></table>';
  }

  function renderEventDetail() {
    return paintCurrent(api('/api/view/event?key=' + encodeURIComponent(S.eventSel)), function (d) {
      var label = d.name || (eventFamilyLabel(d.family) + ' ' + d.eventId);
      var html = '<div class="crumbs"><button class="mini" data-event-back>活动一览</button>'
        + '<span>›</span><span class="small">' + esc(label) + '</span></div>';
      var secDone = d.sections.filter(function (x) { return x.cleared; }).length;
      var qDone = d.quests.filter(function (x) { return x.cleared; }).length;
      html += '<section class="panel"><h2>' + esc(label)
        + ' <span class="tag">' + esc(eventFamilyLabel(d.family)) + '</span>'
        + '<span class="spacer"></span><span class="small">' + esc(d.start || '')
        + ' → ' + esc(d.end || '') + '</span></h2>'
        + '<div class="kvList">'
        + '<div class="kv"><span>剧情小节</span><strong>' + secDone + ' / ' + d.sections.length + '</strong></div>'
        + '<div class="kv"><span>战斗关卡</span><strong>' + qDone + ' / ' + d.quests.length + '</strong></div>'
        + '</div>'
        + '<p class="small">一键通关会连带把首通奖励标记为「已领取」、三条约任务条件置为达成、'
        + '活动任务补到目标次数并标记已领取——但它只写存档标记，不会把道具真正加到背包里。</p>'
        + '<div class="row">'
        + '<button class="mini" data-ev-op="event.clear" data-ev-scope="all">全部通关</button>'
        + '<button class="mini" data-ev-op="event.clear" data-ev-scope="quests">只通战斗</button>'
        + '<button class="mini" data-ev-op="event.reset" data-ev-scope="all">全部重置</button>'
        + '</div></section>';

      // ---- 全部活动统一用标签页 ----------------------------------------
      // 一页堆到底太乱：每类活动都把自己那几个面板分别挂到一个标签下。
      var evTab = S.evTab || 'overview';
      var evTabs = [{ id: 'overview', label: '概览' }];
      if (d.branch) {
        evTabs.push({ id: 'tree', label: '剧情树 (' + Object.keys(d.branch.points).length + ')' });
        var chosenCount = Object.keys(d.branch.alternatives).filter(function (k) {
          return (d.branch.alternatives[k] || 0) > 0;
        }).length;
        var altTotal = Object.keys(branchAltIndex(d.branch)).length;
        if (altTotal) {
          evTabs.push({ id: 'choice', label: '分支选择 (' + chosenCount + '/' + altTotal + ')' });
        }
      }
      if (d.activityItems && d.activityItems.length) {
        evTabs.push({ id: 'items', label: '活动道具 (' + d.activityItems.length + ')' });
      }
      // 分支活动的关卡与剧情只在剧情树里改——树上有解锁门控，
      // 单独开一张表就等于绕开门控。非分支活动才需要关卡列表。
      if (!d.branch && (d.quests.length || d.sections.length)) {
        evTabs.push({ id: 'quests', label: '关卡与剧情 (' + d.quests.length + ')' });
      }
      if (d.adventureMode && d.adventures.length) {
        var seenCount = d.adventures.filter(function (a) { return a.present; }).length;
        evTabs.push({ id: 'story', label: '剧情进度 (' + seenCount
          + '/' + d.adventures.length + ')' });
      }
      if (d.arena) {
        evTabs.push({ id: 'arena', label: '竞技场' });
      }
      // 记住的标签必须属于当前活动：换活动后旧标签（比如分支活动的「剧情树」）
      // 在这里不存在，下面三段渲染全落空就会留一整页空白。
      if (!evTabs.some(function (t) { return t.id === evTab; })) { evTab = evTabs[0].id; }
      // 标签条始终显示：只有一个标签时也留着，否则用户看不出这一页还有哪些块。
      html += '<div class="row tabs">' + evTabs.map(function (t) {
        return '<button class="mini' + (t.id === evTab ? ' on' : '') + '" data-ev-tab="'
          + t.id + '">' + esc(t.label) + '</button>';
      }).join('') + '</div>';

      // ---- 概览：状态 + 一键操作 + 分支选择（有的话放这里，省一个标签）
      if (evTab === 'overview') {
        // 导航摘要：无论什么活动都在，保证概览页不会是空白页。
        var navParts = [];
        if (d.sections.length) {
          navParts.push('剧情小节 ' + d.sections.filter(function (s) { return s.cleared; }).length
            + ' / ' + d.sections.length);
        }
        if (d.quests.length) {
          navParts.push('战斗 ' + qDone + ' / ' + d.quests.length);
        }
        if (d.branch) {
          navParts.push('剧情节点 ' + Object.keys(d.branch.points).length);
        }
        if (d.activityItems.length) {
          navParts.push('专属道具 ' + d.activityItems.length);
        }
        if (d.challenges.length) {
          navParts.push('活动任务 ' + d.challenges.length);
        }
        if (d.heart && d.heart.joined) {
          navParts.push('段位 ' + (d.heart.grade || '—')
            + ' · 勋章 ' + (d.heart.emblem || '—'));
        }
        html += '<section class="panel"><h2>这一页有什么</h2>'
          + (navParts.length
            ? '<div class="row">' + navParts.map(function (t) {
                return '<span class="tag">' + esc(t) + '</span>';
              }).join('') + '</div>'
            : '<p class="small">这个活动在数据包里只有活动条目本身。</p>')
          + '<p class="small">用上面的标签切换：'
          + evTabs.map(function (t) { return esc(t.label); }).join(' · ')
          + '。</p></section>';

        if (d.branch) {
          html += '<section class="panel"><h2>剧情树概览</h2>'
            + '<p class="small">这个活动有 ' + Object.keys(d.branch.points).length
            + ' 个剧情节点，位置与连线取自游戏数据。点上面的「剧情树」看完整地图。</p>'
            + branchChoicesHtml(d.branch) + '</section>';
        }
        if (d.groups.length) {
          html += '<section class="panel"><h2>游戏内分组 <span class="tag">'
            + d.groups.length + ' 组</span></h2>'
            + '<p class="small">分组名取自游戏数据（每日塔按副本类型、集团战按难度档、'
            + '分支活动按分部、魔女战按关卡类型），顺序与游戏内一致。'
            + '每个分组下的关卡在「关卡与剧情」里按组排列。</p>'
            + '<div class="row">' + d.groups.map(function (g) {
                return '<span class="tag">' + esc(g.label) + ' · '
                  + (g.quests || []).length + ' 关</span>';
              }).join('') + '</div></section>';
        }
      }

      // ---- 剧情树（仅分支活动）
      // 游戏按分部切换显示：同一个 (x,y) 在不同分部里各有节点，同时画会重叠。
      // 所以这里也按分部切换，一部一张图。
      if (evTab === 'tree' && d.branch) {
        var branchParts = (d.branch.parts || []).map(function (p) { return p.partNo; })
          .filter(function (v) { return v != null; });
        if (!branchParts.length) { branchParts = [null]; }
        var activePart = S.branchPart;
        if (branchParts.indexOf(activePart) < 0) { activePart = branchParts[0]; }

        html += '<section class="panel"><h2>剧情树 <span class="tag">'
          + Object.keys(d.branch.points).length + ' 个节点</span></h2>';
        if (branchParts.length > 1) {
          html += '<div class="row tabs">' + branchParts.map(function (pn) {
            var partInfo = (d.branch.parts || []).filter(function (p) { return p.partNo === pn; })[0] || {};
            return '<button class="mini' + (pn === activePart ? ' on' : '')
              + '" data-bt-part="' + pn + '">' + esc(partInfo.name || ('第 ' + pn + ' 部'))
              + ' (' + (partInfo.count || '—') + ')</button>';
          }).join('') + '</div>';
          html += '<p class="small">游戏里分部是分开的两张地图，同一坐标在不同部各有节点，'
            + '所以这里也按部切换。</p>';
        }
        html += '<p class="small">点节点看右侧详情，不必滚动。'
          + '节点位置与连线取自游戏数据（pointX / pointY / connectPointId）。</p>';
        html += '<div class="btSplit">'
          + '<div class="btSplitTree">' + branchTreeHtml(d.branch, activePart) + '</div>'
          + '<div class="btSplitSide" data-bt-side></div>'
          + '</div></section>';
      }

      // ---- 分支选择（仅分支活动）
      if (evTab === 'choice' && d.branch) {
        html += branchChoicesHtml(d.branch);
      }

      // ---- 活动道具（所有活动）
      if (evTab === 'items') {
        if (d.branch && d.branch.items && d.branch.items.length) {
          html += branchItemsHtml(d.branch);
        }
        html += activityItemsHtml(d.activityItems);
      }

      // ---- 关卡与剧情（同一条链路：小节=容器，关卡=进度；一起调）
      if (evTab === 'quests' && !d.branch) {
        // 心魔战和别的族一样是活动关卡：进度面板并进同一块，
        // 不单独占标签，也不单独占一块面板。
        html += eventQuestSectionHtml(d.key, d.sections, d.quests,
          heartStateHtml(d.heart));
      }

      // ---- 登录剧情：每一话就是 adventureId 一行的有无
      if (evTab === 'story' && d.adventureMode) {
        html += adventureListHtml(d);
      }

      // 竞技场：字段横跨 userArenaBattle 与 gameUser，两处都读，这里直接可改
      if (d.arena) {
        html += '<section class="panel"><h2>竞技场状态'
          + ' <span class="tag">' + esc(d.arena.currentFreeRankClassType || '—') + '</span></h2>'
          + '<p class="small">服务端读 <code>userArenaBattle</code> 和 <code>gameUser</code> 两处；'
          + '两个积分字段在这里始终一起写，段位由积分推算所以只读。</p>'
          + '<table class="miniTable"><thead><tr><th>字段</th><th>归属</th>'
          + '<th>当前值</th><th>操作</th></tr></thead><tbody>';
        d.arena.rows.forEach(function (row) {
          html += '<tr><td><div>' + esc(ARENA_LABELS[row.field] || row.field) + '</div>'
            + '<div class="small">' + esc(row.field) + '</div></td>'
            + '<td class="small">' + esc(row.scope) + '</td>'
            + '<td>' + (row.editable
              ? '<span class="num" data-real>' + esc(row.value) + '</span>'
                + '<input type="number" min="0" placeholder="新值" value=""'
                + ' data-event-arena-field="' + esc(row.field) + '">'
              : '<span class="tag">' + esc(row.value) + '</span>') + '</td>'
            + '<td>' + (row.editable
              ? '<button class="mini" data-event-arena-save="1">写入</button>'
              : '<span class="small">只读</span>') + '</td></tr>';
        });
        html += '</tbody></table>';
        if (d.arena.rankingPeriods.length) {
          html += '<h3>排名赛各期</h3><table class="miniTable"><thead><tr>'
            + '<th>活动</th><th>积分</th><th>完成场次</th><th>对战天数</th><th>战报</th>'
            + '</tr></thead><tbody>'
            + d.arena.rankingPeriods.map(function (p) {
                return '<tr><td>' + esc(p.eventId) + '</td><td>' + esc(p.point)
                  + '</td><td>' + esc(p.completed) + '</td><td>' + esc(p.days)
                  + '</td><td>' + esc(p.receipts) + '</td></tr>';
              }).join('')
            + '</tbody></table>';
        } else {
          html += '<p class="small">这份存档没有排名赛记录（profile.localArenaRanking 不存在），'
            + '说明这一期没打过。</p>';
        }
        html += '<p class="small">战报存档：' + d.arena.historyCount + ' 条</p></section>';
      }

      // 活动任务（挑战表）：博物馆 25 条、scene0 6 条走这里
      if (d.challenges.length) {
        var chalDone = d.challenges.filter(function (c) { return c.clearedCount > 0; }).length;
        html += '<section class="panel"><h2>活动任务 <span class="small">'
          + chalDone + ' / ' + d.challenges.length + '</span></h2>'
          + '<p class="small">这些任务记在挑战表里，达成次数与目标次数可直接改。</p>'
          // 当前值只读显示，写入框留空：两者合一会让输入缓存把服务端新值顶掉。
          + '<table class="miniTable"><thead><tr><th>任务</th><th>关联关卡</th>'
          + '<th>达成 / 目标</th><th>状态</th><th>写入达成</th><th>操作</th></tr></thead><tbody>';
        d.challenges.forEach(function (c) {
          var done = c.count > 0 && c.clearedCount >= c.count;
          html += '<tr class="' + (done ? 'doneRow' : '') + '">'
            + '<td><div>' + esc(c.label) + '</div>'
            + '<div class="small">' + esc(c.challengeId)
            + (c.table ? ' · ' + esc(c.table) : ' · 存档无记录') + '</div></td>'
            + '<td class="small">' + (c.questBattleId ? esc(c.questBattleId) : '—')
            + (c.note ? '<br>' + esc(c.note) : '') + '</td>'
            + '<td class="num">' + esc(c.clearedCount) + ' / ' + esc(c.count) + '</td>'
            + '<td>' + (done ? '<span class="tag ok">已达成</span>'
              : (c.clearedCount > 0 ? '<span class="tag">进行中</span>'
                : '<span class="tag">未开始</span>')) + '</td>'
            + '<td><input type="number" min="0" placeholder="次数" value=""'
            + ' data-chal-done="' + c.challengeId + '"></td>'
            + '<td><button class="mini" data-chal-save="' + c.challengeId + '">写入</button>'
            + '<button class="mini" data-chal-fill="' + c.challengeId + '"'
            + ' data-chal-target-val="' + esc(c.count) + '">补满</button></td></tr>';
        });
        html += '</tbody></table></section>';
      }

      if (!d.sections.length && !d.quests.length && !d.challenges.length
          && !d.arena && !d.heart && !d.adventures.length) {
        html += '<section class="panel"><h2>没有独立状态字段</h2>'
          + '<p class="small">' + esc(eventFamilyLabel(d.family))
          + ' 在数据包里只有活动条目，没有小节、战斗或挑战行，存档也没有对应状态。</p></section>';
      }

      $('main').innerHTML = html;
      $('main').querySelector('[data-event-back]').addEventListener('click', function () {
        S.eventSel = null;
        render();
      });
      $('main').querySelectorAll('[data-goto-tab]').forEach(function (b) {
        b.addEventListener('click', function () {
          S.eventSel = null;
          S.tab = b.getAttribute('data-goto-tab');
          syncHash();
          renderTabs();
          render();
        });
      });
      $('main').querySelectorAll('details.tree').forEach(function (node) {
        node.addEventListener('toggle', function () {
          var key = node.getAttribute('data-key');
          if (key) { S.open[key] = node.open; }
        });
      });
      $('main').querySelectorAll('[data-ev-op]').forEach(function (b) {
        b.addEventListener('click', function () {
          edit([{ op: b.getAttribute('data-ev-op'), key: S.eventSel,
                  scope: b.getAttribute('data-ev-scope'),
                  // 一键通关默认连首通奖励、任务条件、活动任务一起处理
                  rewardDone: true, challenges: true, claimChallenges: true }]);
        });
      });

      // ---- 分支活动：点节点看详情
      var eventId = d.branch ? d.branch.eventId : null;
      $('main').querySelectorAll('[data-bt-part]').forEach(function (b) {
        b.addEventListener('click', function () {
          S.branchPart = Number(b.getAttribute('data-bt-part'));
          S.branchPoint = null;
          render();
        });
      });
      $('main').querySelectorAll('[data-ev-tab]').forEach(function (b) {
        b.addEventListener('click', function () {
          S.evTab = b.getAttribute('data-ev-tab');
          S.branchPoint = null;
          render();
        });
      });
      // 分支选择的 details 也要记录展开状态，否则重绘后总是回到默认
      bindTree('eventChoice');
      bindTree('eventQuest');
      bindBranchTreeNodes(d.branch);
      // 选分支
      $('main').querySelectorAll('[data-bt-choice]').forEach(function (b) {
        b.addEventListener('click', function () {
          // 只刷新这一块：整页重绘会把展开状态和滚动位置都冲掉
          var holder = b.closest('[data-ev-choice-body]');
          edit([{ op: 'branch.choice', eventId: eventId,
                  alternativeId: Number(b.getAttribute('data-bt-choice')),
                  cleared: b.getAttribute('data-bt-value') === '1' }],
               function () { refreshChoiceBody(holder); });
        });
      });
      // 单节点通关 / 回退
      bindBranchSideButtons(d.branch);
      // 活动道具数量：点「写入」或回车提交。
      // 不用隐式 change 提交——失焦就生效在前端没有任何提示，
      // 用户不知道自己改了到底算不算数；触摸设备上更是看不出来。
      $('main').querySelectorAll('[data-ai-item]').forEach(function (input) {
        function commitActivityItem() {
          var want = Number(input.value);
          if (!isFinite(want) || want < 0) { return; }
          edit([{ op: 'branch.item', itemId: input.getAttribute('data-ai-item'),
                  quantity: Math.floor(want) }]);
        }
        var go = input.parentNode.querySelector('[data-ai-item-save]');
        if (go) { go.addEventListener('click', commitActivityItem); }
        input.addEventListener('keydown', function (ev) {
          if (ev.key !== 'Enter') { return; }
          ev.preventDefault();
          commitActivityItem();
        });
      });
      // 分支道具数量：同上
      $('main').querySelectorAll('[data-bt-item]').forEach(function (input) {
        function commit() {
          var want = Number(input.value);
          if (!isFinite(want) || want < 0) { return; }
          edit([{ op: 'branch.item', itemId: input.getAttribute('data-bt-item'),
                  quantity: Math.floor(want) }]);
        }
        var go = input.parentNode.querySelector('[data-bt-item-save]');
        if (go) { go.addEventListener('click', commit); }
        input.addEventListener('keydown', function (ev) {
          if (ev.key !== 'Enter') { return; }
          ev.preventDefault();
          commit();
        });
      });
      // 首次渲染时若已选中节点，把侧栏填上（后续点击走局部刷新）
      if (d.branch && S.branchPoint) {
        var sideHost = $('main').querySelector('[data-bt-side]');
        if (sideHost) { sideHost.innerHTML = branchPointHtml(d.branch, S.branchPoint); }
      }
      $('main').querySelectorAll('[data-ev-group]').forEach(function (b) {
        b.addEventListener('click', function (event) {
          event.preventDefault();
          edit([{ op: 'event.groupSet', key: b.getAttribute('data-ev-group-key'),
                  group: b.getAttribute('data-ev-group'),
                  cleared: b.getAttribute('data-ev-group-to') === '1' }]);
        });
      });
      $('main').querySelectorAll('[data-ev-sec]').forEach(function (b) {
        b.addEventListener('click', function () {
          edit([{ op: 'event.sectionSet', key: b.getAttribute('data-ev-sec-key'),
                  sectionId: Number(b.getAttribute('data-ev-sec')),
                  cleared: b.getAttribute('data-ev-sec-to') === '1' }]);
        });
      });
      $('main').querySelectorAll('[data-ev-q]').forEach(function (b) {
        b.addEventListener('click', function () {
          edit([{ op: 'event.questSet', key: b.getAttribute('data-ev-q-key'),
                  questBattleId: Number(b.getAttribute('data-ev-q')),
                  cleared: b.getAttribute('data-ev-q-to') === '1' }]);
        });
      });
      $('main').querySelectorAll('[data-ev-reward]').forEach(function (b) {
        b.addEventListener('click', function () {
          edit([{ op: 'event.questSet', key: b.getAttribute('data-ev-reward-key'),
                  questBattleId: Number(b.getAttribute('data-ev-reward')),
                  rewardDone: b.getAttribute('data-ev-reward-to') === '1' }]);
        });
      });
      $('main').querySelectorAll('[data-ev-ms]').forEach(function (b) {
        b.addEventListener('click', function () {
          var index = Number(b.getAttribute('data-ev-ms-index'));
          var questId = Number(b.getAttribute('data-ev-ms'));
          var wasOn = b.classList.contains('on');
          var op = { op: 'event.questSet', key: b.getAttribute('data-ev-ms-key'),
                     questBattleId: questId, missions: [] };
          // 服务端要求一次给全三个任务，未点的那两项保持当前状态
          var row = b.closest('tr');
          row.querySelectorAll('[data-ev-ms]').forEach(function (other) {
            var otherIndex = Number(other.getAttribute('data-ev-ms-index'));
            var otherOn = other.classList.contains('on');
            op.missions.push(otherIndex === index ? !wasOn : otherOn ? true : false);
          });
          edit([op]);
        });
      });
      $('main').querySelectorAll('[data-ev-count]').forEach(function (input) {
        input.addEventListener('change', function () {
          var value = readRequiredInteger(input, 0, 999999);
          if (value === null) { return; }
          edit([{ op: 'event.questSet', key: input.getAttribute('data-ev-count-key'),
                  questBattleId: Number(input.getAttribute('data-ev-count')),
                  clearCount: value }]);
        });
      });
      $('main').querySelectorAll('[data-event-arena-save]').forEach(function (button) {
        button.addEventListener('click', function () {
          var input = button.closest('tr').querySelector('[data-event-arena-field]');
          var value = readRequiredInteger(input, 0, 999999);
          if (value === null) { return; }
          var op = { op: 'arena.set' };
          op[input.getAttribute('data-event-arena-field')] = value;
          edit([op]);
        });
      });
      $('main').querySelectorAll('[data-chal-save]').forEach(function (button) {
        button.addEventListener('click', function () {
          var id = button.getAttribute('data-chal-save');
          var row = button.closest('tr');
          var doneInput = row.querySelector('[data-chal-done]');
          // 只写达成次数；目标次数是数据包里的定义，不在这里改
          if (!doneInput.value.trim()) {
            toast('先在「写入达成」框里填一个次数');
            doneInput.focus();
            return;
          }
          var done = readRequiredInteger(doneInput, 0, 999999);
          if (done === null) { return; }
          var op = { op: 'event.challengeSet', key: S.eventSel,
                     challengeId: Number(id), clearedCount: done };
          edit([op], function () {
            doneInput.value = '';
            return Promise.resolve();
          });
        });
      });
      // 登录剧情：单话与批量
      $('main').querySelectorAll('[data-adv]').forEach(function (button) {
        button.addEventListener('click', function () {
          edit([{ op: 'event.adventureSet', key: d.key,
                  adventureId: button.getAttribute('data-adv'),
                  seen: button.getAttribute('data-adv-to') === '1' }]);
        });
      });
      $('main').querySelectorAll('[data-adv-all]').forEach(function (button) {
        button.addEventListener('click', function () {
          var want = button.getAttribute('data-adv-all') === '1';
          var ops = d.adventures
            .filter(function (a) { return a.present !== want; })
            .map(function (a) {
              return { op: 'event.adventureSet', key: d.key,
                       adventureId: a.adventureId, seen: want };
            });
          if (!ops.length) { toast('已经全部是这个状态'); return; }
          edit(ops);
        });
      });
      // 心魔战：单字段写入
      $('main').querySelectorAll('[data-heart-save]').forEach(function (button) {
        button.addEventListener('click', function () {
          var field = button.getAttribute('data-heart-save');
          var input = button.closest('tr').querySelector('[data-heart-field]');
          if (!input.value.trim()) {
            toast('先在「写入」框里填一个新值');
            input.focus();
            return;
          }
          var value = readRequiredInteger(input, 0, 2147483647);
          if (value === null) { return; }
          var op = { op: 'heart.set', eventId: d.heart.eventId };
          op[field] = value;
          edit([op]);
        });
      });
      // 快捷：按当前上限填满 / 全部清零
      $('main').querySelectorAll('[data-heart-quick]').forEach(function (button) {
        button.addEventListener('click', function () {
          var mode = button.getAttribute('data-heart-quick');
          var op = { op: 'heart.set', eventId: d.heart.eventId };
          if (mode === 'zero') {
            ['totalGp', 'totalDamage', 'maxDailyDamage', 'lastDamage', 'maxDamage',
             'takeOverMp', 'takeOverChargeCount'].forEach(function (k) { op[k] = 0; });
          } else {
            var b = d.heart.battle || {};
            var m = d.heart.member || {};
            var top = (b.gradeLadder || []).slice(-1)[0];
            var topEmblem = (b.emblemLadder || []).slice(-1)[0];
            if (top) { op.totalGp = top.gp; }
            if (topEmblem) { op.maxDailyDamage = topEmblem.damage; }
            op.remainBattleCount = b.dailyBattles || 3;
            op.takeOverMp = m.takeOverMp || 0;
          }
          edit([op]);
        });
      });
      $('main').querySelectorAll('[data-chal-fill]').forEach(function (button) {
        button.addEventListener('click', function () {
          var id = button.getAttribute('data-chal-fill');
          var target = Number(button.getAttribute('data-chal-target-val')) || 0;
          if (!target) {
            toast('这个任务没有目标次数');
            return;
          }
          edit([{ op: 'event.challengeSet', key: S.eventSel, challengeId: Number(id),
                  clearedCount: target }]);
        });
      });
    });
  }

  function renderEvents() {
    if (S.eventSel) { return renderEventDetail(); }
    var tabId = 'events';
    var page = pageOf(tabId);
    var only = (S.eventsNav && S.eventsNav.only) || '';
    var family = (S.eventsNav && S.eventsNav.family) || '';
    var url = '/api/view/events?q=' + encodeURIComponent(page.q || '')
      + '&only=' + encodeURIComponent(only)
      + '&family=' + encodeURIComponent(family)
      + '&offset=' + page.offset + '&limit=500';
    return paintCurrent(api(url), function (data) {
      var html = '<div class="toolbar">'
        + '<input type="text" data-search placeholder="搜索活动名或活动号">'
        + '<select data-event-only>'
        + '<option value="">全部</option>'
        + '<option value="cleared"' + (only === 'cleared' ? ' selected' : '') + '>已通关</option>'
        + '<option value="uncleared"' + (only === 'uncleared' ? ' selected' : '') + '>未通关</option>'
        + '<option value="untouched"' + (only === 'untouched' ? ' selected' : '') + '>存档无记录</option>'
        + '</select>'
        + '<select data-event-family><option value="">族：全部</option>'
        + (data.families || []).map(function (f) {
            return '<option value="' + esc(f.key) + '"'
              + (f.key === family ? ' selected' : '') + '>' + esc(eventFamilyLabel(f.key))
              + ' (' + f.count + ')</option>';
          }).join('')
        + '</select>'
        + '<button class="mini" data-event-timeline="1">按时间线浏览</button>'
        + '<span class="spacer"></span>'
        + '<span class="small">' + data.total + ' / ' + data.catalogTotal + ' 个活动</span></div>';

      if (!data.rows.length) {
        html += '<div class="empty">没有匹配的活动</div>';
      } else {
        html += '<table class="miniTable"><thead><tr>'
          + '<th>活动</th><th>分组</th><th>时间</th><th>剧情</th><th>战斗</th><th>操作</th>'
          + '</tr></thead><tbody>';
        data.rows.forEach(function (row) {
          var label = row.name || (eventFamilyLabel(row.family) + ' ' + row.eventId);
          var secText = row.sectionCount
            ? row.sectionCleared + ' / ' + row.sectionCount : '—';
          var questText = row.questCount
            ? row.questCleared + ' / ' + row.questCount : '—';
          var badge = row.questCount && row.questCleared === row.questCount
            ? '<span class="tag ok">已通关</span>'
            : (row.touched ? '<span class="tag">进行中</span>' : '<span class="tag">未开始</span>');
          var groupTags = (row.groups || []).slice(0, 5).map(function (g) {
            return '<span class="tag">' + esc(g) + '</span>';
          }).join(' ');
          if ((row.groups || []).length > 5) {
            groupTags += ' <span class="small">+' + (row.groups.length - 5) + '</span>';
          }
          html += '<tr>'
            + '<td><button class="mini" data-event-open="' + esc(row.key) + '">' + esc(label) + '</button> '
            + badge + '</td>'
            + '<td class="small">' + (groupTags || '—') + '</td>'
            + '<td class="small">' + esc(row.start || '') + '<br>' + esc(row.end || '') + '</td>'
            + '<td class="small">' + secText + '</td>'
            + '<td class="small">' + questText + '</td>'
            + '<td><button class="mini" data-event-clear="' + esc(row.key) + '">通关</button>'
            + '<button class="mini" data-event-reset="' + esc(row.key) + '">重置</button></td>'
            + '</tr>';
        });
        html += '</tbody></table>';
      }
      $('main').innerHTML = html;
      searchBox(tabId, '搜索活动', render);

      var onlyEl = $('main').querySelector('[data-event-only]');
      onlyEl.value = only;
      onlyEl.addEventListener('change', function () {
        S.eventsNav = { only: onlyEl.value, family: family };
        page.offset = 0;
        render();
      });
      var famEl = $('main').querySelector('[data-event-family]');
      famEl.addEventListener('change', function () {
        S.eventsNav = { only: only, family: famEl.value };
        page.offset = 0;
        render();
      });
      $('main').querySelectorAll('[data-event-open]').forEach(function (b) {
        b.addEventListener('click', function () {
          S.eventSel = b.getAttribute('data-event-open');
          S.branchPoint = null;
          S.evTab = null;   // 交给详情页按活动实际有的标签选默认
          render();
        });
      });
      $('main').querySelectorAll('[data-event-clear]').forEach(function (b) {
        b.addEventListener('click', function () {
          edit([{ op: 'event.clear', key: b.getAttribute('data-event-clear') }]);
        });
      });
      $('main').querySelectorAll('[data-event-reset]').forEach(function (b) {
        b.addEventListener('click', function () {
          edit([{ op: 'event.reset', key: b.getAttribute('data-event-reset') }]);
        });
      });
      // 时间线浏览：复用道具页那套日历选择器，选中某个活动窗口后直接跳到该活动。
      var tlBtn = $('main').querySelector('[data-event-timeline]');
      if (tlBtn) {
        tlBtn.addEventListener('click', function () {
          openTimelinePicker(function (row) {
            var key = eventKeyForTimelineRow(row, data.rows);
            if (!key) { toast('这个活动在活动目录里没有对应条目'); return; }
            S.eventSel = key;
            S.branchPoint = null;
            S.evTab = null;
            render();
          });
        });
      }
    });
  }

  // 时间线的行用的是族 + 活动号，活动目录用的是族 + 活动号拼的 key，
  // 两边族名一致时可以直接对上；对不上就按活动号找。
  function eventKeyForTimelineRow(row, catalogRows) {
    if (!row) { return null; }
    var family = row.familyKey, activityId = row.activityId;
    var byKey = catalogRows.filter(function (r) {
      return r.family === family && String(r.eventId) === String(activityId);
    });
    if (byKey.length) { return byKey[0].key; }
    var byId = catalogRows.filter(function (r) {
      return String(r.eventId) === String(activityId);
    });
    return byId.length ? byId[0].key : null;
  }

  function renderChapters() {
    if (S.sectionSel) { return renderSectionDetail(); }
    if (S.chapterMap) { return renderChapterMap(); }
    return paintCurrent(api('/api/view/chapters'), function (data) {
      var html = '<div class="toolbar"><button data-clear>全部章节标记已通</button>'
        + '<button data-reset>全部章节标记未通</button><span class="spacer"></span>'
        + '<span class="small">共 ' + data.total + ' 章</span></div>'
        + '<p class="small policyNote">策略：<b>整章通关</b> 把该章全部小节设为已通关。'
        + '章节的「已通」状态由内部小节自动推导——有不没通关的小节就不会显示已通；'
        + '下一章的入口也只在当前章真的全部通关后打开。</p>';
      var groups = [];
      var groupIndex = {};
      data.rows.forEach(function (row) {
        var label = row.partLabel || '其他';
        if (!groupIndex[label]) {
          groupIndex[label] = { label: label, rows: [] };
          groups.push(groupIndex[label]);
        }
        groupIndex[label].rows.push(row);
      });
      groups.forEach(function (group) {
        html += '<section class="panel"><h2>' + esc(group.label)
          + ' <span class="small">' + group.rows.length + ' 章</span></h2>'
          + '<table><thead><tr><th>章节</th><th>标题</th><th>类型</th><th>小节进度</th><th>状态</th><th>操作</th></tr></thead><tbody>';
        group.rows.forEach(function (row) {
          html += '<tr><td>' + esc(row.no || row.chapterId) + '</td><td>' + esc(row.title || '') + '</td>'
            + '<td class="small">' + esc(row.chapterType || row.questType || '')
          + (row.hasQuests ? '' : ' <span class="tag warn">纯剧情</span>') + '</td>'
            + '<td class="num">' + esc(row.clearedSections) + ' / ' + esc(row.sectionCount)
            + (row.requiredCount ? '<span class="small">（必需 ' + esc(row.requiredCleared) + '/'
              + esc(row.requiredCount) + '）</span>' : '') + '</td><td>'
            + (row.cleared ? '<span class="tag ok">已通关</span>'
              : (row.clearedSections > 0 ? '<span class="tag">进行中</span>'
                : '<span class="tag">未开始</span>')) + '</td><td>'
            + (row.cleared
              ? '<button class="mini" data-chapter-run="' + esc(row.chapterId)
                + '" data-run-to="0">整章回退</button>'
              : '<button class="mini" data-chapter-run="' + esc(row.chapterId)
                + '" data-run-to="1">' + (row.hasQuests ? '整章通关' : '剧情通关') + '</button>')
            + ' <button class="mini" data-chapter-tree="' + esc(row.chapterId) + '">详情</button>'
            + '</td></tr>';
        });
        html += '</tbody></table></section>';
      });
      $('main').innerHTML = html;
      $('main').querySelectorAll('[data-chapter-run]').forEach(function (button) {
        button.addEventListener('click', function () {
          edit([{ op: 'chapter.clear',
                  chapterId: Number(button.getAttribute('data-chapter-run')),
                  cleared: button.getAttribute('data-run-to') === '1' }]);
        });
      });
      $('main').querySelectorAll('[data-chapter-tree]').forEach(function (button) {
        button.addEventListener('click', function () {
          S.chapterMap = String(button.getAttribute('data-chapter-tree'));
          render();
        });
      });
      $('main').querySelector('[data-clear]').addEventListener('click', function () {
        edit([{ op: 'chapter.bulk', cleared: true }]);
      });
      $('main').querySelector('[data-reset]').addEventListener('click', function () {
        edit([{ op: 'chapter.bulk', cleared: false }]);
      });
    });
  }

  // ------------------------------------------------------------ 挑战

  // 挑战的完成标志：clearedAt（达成）/ receivedAt（已领取）。
  // 这两个时间戳才是游戏判定「是否达成」的依据（missions.js:47），
  // clearedCount 只是计数器。写入统一用当前系统时间。
  function stampCell(table, challengeId, field, value) {
    return '<span class="tag ' + (value ? 'ok' : '') + '">'
      + (value ? esc(String(value).slice(0, 16)) : '无') + '</span> '
      + '<button class="mini" data-chal-stamp="' + esc(table) + '"'
      + ' data-chal-stamp-id="' + esc(challengeId) + '"'
      + ' data-chal-stamp-field="' + field + '"'
      + ' data-chal-stamp-to="' + (value ? '0' : '1') + '">'
      + (value ? '清除' : '标记') + '</button>';
  }

  function renderChallenges() {
    return paintCurrent(api('/api/view/challenges'), function (data) {
      var html = '<p class="small">目标次数取自官方条件文案（如「通关剧情3次」）；没有条件文案的 '
        + data.hiddenUnknown + ' 条不显示；' + data.withoutTarget
        + ' 条官方未提供目标次数，目标列显示「—」（编辑器不从文案推测）。已达成是累计次数，不是开关。</p>';
      data.groups.forEach(function (group) {
        html += '<section class="panel"><h2>' + esc(group.label) + ' <span class="small">（'
          + group.total + ' 条 · ' + esc(group.table) + '）</span></h2>'
          + '<div class="toolbar">'
          + '<button data-fill="' + esc(group.table) + '">全部达成</button>'
          + '<button data-claim="' + esc(group.table) + '">全部领取</button>'
          + '<button data-zero="' + esc(group.table) + '">全部清零</button></div>'
          + '<table><thead><tr><th>条件</th><th>目标</th><th>当前值</th><th>写入</th>'
          + '<th>达成标志</th><th>领取标志</th></tr></thead><tbody>';
        group.rows.forEach(function (row) {
          // 游戏判定「是否达成」同时看 clearedCount 和 clearedAt；
          // 有 receivedAt 则视为已领取（missions.js:46 直接判不可再达成）。
          html += '<tr><td><b>' + esc(nl(row.label)) + '</b> <span class="small">#'
            + esc(row.challengeId) + '</span></td>'
            + '<td class="num">' + (row.target === null || row.target === undefined ? '—' : row.target) + '</td>'
            // 真实值与待输入值分开：左边只读显示存档现值，右边是用户要写的值。
            // 合在一个框里时，「显示真实值」与「缓存用户没提交的输入」会互相覆盖——
            // 改成 10 之后点全部清零，服务端写 0，框却被缓存的 10 顶回去。
            + '<td class="num" data-ch-real="' + esc(row.challengeId) + '">'
            + esc(row.clearedCount) + '</td>'
            + '<td><input data-ch type="number" min="0" placeholder="新值" value=""> '
            + '<button class="mini" data-apply-ch="' + esc(group.table) + '" data-id="'
            + esc(row.challengeId) + '">应用</button></td>'
            + '<td>' + stampCell(group.table, row.challengeId, 'clearedAt', row.clearedAt) + '</td>'
            + '<td>' + stampCell(group.table, row.challengeId, 'receivedAt', row.receivedAt) + '</td>'
            + '</tr>';
        });
        html += '</tbody></table></section>';
      });
      $('main').innerHTML = html;
      $('main').querySelectorAll('[data-apply-ch]').forEach(function (button) {
        button.addEventListener('click', function () {
          var input = button.closest('tr').querySelector('[data-ch]');
          // 输入框只放用户要写的值，空着就是不写（避免把"没填"当成写 0）
          if (!input.value.trim()) {
            toast('先在「写入」框里填一个新值');
            input.focus();
            return;
          }
          var value = readRequiredInteger(input);
          if (value === null) { return; }
          var table = button.getAttribute('data-apply-ch');
          var id = Number(button.getAttribute('data-id'));
          edit([{ op: 'challenge.set', table: table, challengeId: id,
                  clearedCount: value }], function () {
            // 写入成功后把输入框清空，真实值列由下一次渲染刷新
            input.value = '';
            var real = button.closest('tr').querySelector('[data-ch-real]');
            if (real) { real.textContent = value; }
            return Promise.resolve();
          });
        });
      });
      // 达成 / 领取时间戳：标记用当前系统时间，清除就是删掉这个键。
      $('main').querySelectorAll('[data-chal-stamp]').forEach(function (button) {
        button.addEventListener('click', function () {
          var op = { op: 'challenge.set', table: button.getAttribute('data-chal-stamp'),
                     challengeId: Number(button.getAttribute('data-chal-stamp-id')) };
          op[button.getAttribute('data-chal-stamp-field')] =
            button.getAttribute('data-chal-stamp-to') === '1';
          edit([op]);
        });
      });
      // 全部达成：次数补到目标，并补达成时间戳
      $('main').querySelectorAll('[data-fill]').forEach(function (button) {
        button.addEventListener('click', function () {
          edit([{ op: 'challenge.clear', table: button.getAttribute('data-fill'),
            clearedCount: 1, byTarget: true, stamp: 'clearedAt' }]);
        });
      });
      // 全部领取：先达成，再补领取时间戳
      $('main').querySelectorAll('[data-claim]').forEach(function (button) {
        button.addEventListener('click', function () {
          edit([{ op: 'challenge.clear', table: button.getAttribute('data-claim'),
            clearedCount: 1, byTarget: true, stamp: 'receivedAt' }]);
        });
      });
      $('main').querySelectorAll('[data-zero]').forEach(function (button) {
        button.addEventListener('click', function () {
          edit([{ op: 'challenge.clear', table: button.getAttribute('data-zero'), clearedCount: 0 }]);
        });
      });
    });
  }

  // ------------------------------------------------------------ 扭蛋

  function renderGacha() {
    return paintCurrent(api('/api/view/gacha'), function (data) {
      var html = '<section class="panel"><h2>扭蛋计数（userGachaKindList）</h2>'
        + '<div class="toolbar"><button data-reset>全部 kinds 总次数清零</button>'
        + '<span class="spacer"></span><span class="small">每行可单独设置总次数</span></div>'
        + '<table><thead><tr><th>gachaKindId</th><th>总次数</th><th>日</th><th>周</th><th>月</th><th>最近</th></tr></thead><tbody>';
      data.kinds.forEach(function (row) {
        html += '<tr><td><b>' + esc(row.label || '扭蛋种类') + '</b> <span class="small">#'
          + esc(row.gachaKindId) + '</span></td>'
          + '<td><input data-gk="' + esc(row.gachaKindId) + '" type="number" min="0" value="'
          + esc(row.totalCount) + '"> <button class="mini" data-apply-gk="' + esc(row.gachaKindId)
          + '">应用</button></td>'
          + '<td class="num">' + fmt(row.dailyCount) + '</td><td class="num">' + fmt(row.weeklyCount)
          + '</td><td class="num">' + fmt(row.monthlyCount) + '</td><td class="small">'
          + esc(row.recentGachaAt || '') + '</td></tr>';
      });
      html += '</tbody></table></section>';
      html += '<section class="panel"><h2>扭蛋组（userGachaGroupList）</h2>'
        + '<table><thead><tr><th>gachaGroupId</th><th>count</th><th>paid</th><th>总次数</th><th>日</th><th>最近</th></tr></thead><tbody>';
      data.groups.forEach(function (row) {
        html += '<tr><td><b>' + esc(row.label || '扭蛋组') + '</b> <span class="small">#'
          + esc(row.gachaGroupId) + '</span></td>'
          + '<td><input data-gg="' + esc(row.gachaGroupId) + '" type="number" min="0" value="'
          + esc(row.count) + '"> <button class="mini" data-apply-gg="' + esc(row.gachaGroupId)
          + '">应用</button></td>'
          + '<td class="num">' + fmt(row.paid) + '</td><td class="num">' + fmt(row.totalCount)
          + '</td><td class="num">' + fmt(row.dailyCount) + '</td><td class="small">'
          + esc(row.recentGachaAt || '') + '</td></tr>';
      });
      html += '</tbody></table></section>';
      html += '<p class="small">扭蛋回执：' + fmt(data.receiptCount) + ' 条</p>';
      $('main').innerHTML = html;
      $('main').querySelectorAll('[data-apply-gk]').forEach(function (button) {
        button.addEventListener('click', function () {
          var input = button.closest('tr').querySelector('[data-gk]');
          var value = readRequiredInteger(input);
          if (value === null) { return; }
          edit([{ op: 'gacha.set', field: 'totalCount', value: value,
            gachaKindId: Number(button.getAttribute('data-apply-gk')) }]);
        });
      });
      $('main').querySelectorAll('[data-apply-gg]').forEach(function (button) {
        button.addEventListener('click', function () {
          var input = button.closest('tr').querySelector('[data-gg]');
          var value = readRequiredInteger(input);
          if (value === null) { return; }
          edit([{ op: 'gacha.set', field: 'count', value: value,
            gachaGroupId: Number(button.getAttribute('data-apply-gg')) }]);
        });
      });
      $('main').querySelector('[data-reset]').addEventListener('click', function () {
        edit([{ op: 'gacha.set', field: 'totalCount', value: 0, all: true }]);
      });
    });
  }

  // ------------------------------------------------------------ 养成素材（gift）

  function renderGifts() {
    return paintCurrent(api('/api/view/gifts'), function (data) {
      var groups = data.groups || [], host = $('main'), page = pageOf('gifts');
      if (!groups.length) {
        host.innerHTML = '<div class="empty">没有养成素材</div>';
        return;
      }
      if (!groups.some(function (group) { return group.label === S.giftTab; })) {
        S.giftTab = groups[0].label;
      }
      // 这个搜索是纯前端过滤、不重绘，输入即生效；按钮只为移动端补一个
      // 可点的提交途径（软键盘不保证有回车键）。
      var html = '<div class="toolbar"><input type="search" data-search aria-label="搜索全部养成素材" placeholder="搜索全部素材名称或 ID">'
        + '<button class="mini" type="button" data-search-go="1">搜索</button>'
        + '<span class="spacer"></span><span class="small" role="status" data-summary></span></div><div class="subtabs">';
      groups.forEach(function (group) {
        html += '<button class="subtab" data-gift-tab="' + esc(group.label) + '">' + esc(group.label)
          + ' <span class="small">' + esc(group.total) + '</span></button>';
      });
      host.innerHTML = html + '</div><div class="grid"></div><div class="empty" data-empty hidden>没有匹配的素材</div>';
      var search = host.querySelector('[data-search]'), grid = host.querySelector('.grid');
      var tabs = host.querySelectorAll('[data-gift-tab]'), tiles = new Map();
      search.value = page.q || '';
      function tileFor(row) {
        if (tiles.has(row.giftId)) { return tiles.get(row.giftId); }
        var wrap = document.createElement('div');
        wrap.innerHTML = tileHtml(thumb(row.icon, row.name, 'icon'), row.name, '#' + row.giftId,
          // 持有量由 statLine 显示，这里只放写入框
          '<div class="row"><input data-gift type="number" min="0" placeholder="新值" value="">'
            + '<button class="mini" data-save>应用</button></div>'
            + statLine([['持有', row.quantity], ['累计', row.total]]),
          row.owned ? '<span class="tag ok">已拥有</span>' : '<span class="tag">未拥有</span>');
        var tile = wrap.firstElementChild;
        tile.querySelector('[data-save]').addEventListener('click', function () {
          var value = readRequiredInteger(tile.querySelector('[data-gift]'));
          if (value !== null) { edit([{ op: 'gift.set', giftId: row.giftId, quantity: value }]); }
        });
        tiles.set(row.giftId, tile);
        return tile;
      }
      function showRows() {
        var query = search.value.trim().toLowerCase(), byId = query.charAt(0) === '#';
        var fragment = document.createDocumentFragment(), hits = 0;
        groups.forEach(function (group) {
          if (!query && group.label !== S.giftTab) { return; }
          group.rows.forEach(function (row) {
            var id = String(row.giftId);
            if (query && !(byId ? query.length > 1 && id.indexOf(query.slice(1)) >= 0 :
                id.indexOf(query) >= 0 || String(row.name).toLowerCase().indexOf(query) >= 0)) { return; }
            fragment.appendChild(tileFor(row));
            hits++;
          });
        });
        grid.textContent = '';
        grid.appendChild(fragment);
        host.querySelector('[data-empty]').hidden = hits !== 0;
        host.querySelector('[data-summary]').textContent = query ? '全部分类 · 匹配 ' + hits + ' 种' :
          data.total + ' 种 · ' + groups.length + ' 类（未拥有显示 0）';
        tabs.forEach(function (button) {
          var selected = !query && button.getAttribute('data-gift-tab') === S.giftTab;
          button.classList.toggle('active', selected);
          button.setAttribute('aria-pressed', String(selected));
        });
      }
      tabs.forEach(function (button) {
        button.addEventListener('click', function () {
          S.giftTab = button.getAttribute('data-gift-tab');
          search.value = page.q = '';
          showRows();
        });
      });
      search.addEventListener('input', function () { page.q = search.value; showRows(); });
      // 移动端点按钮：收起软键盘并确保已按当前内容筛过
      var goGift = host.querySelector('[data-search-go]');
      if (goGift) {
        goGift.addEventListener('click', function () {
          page.q = search.value;
          showRows();
          if (search.blur) { search.blur(); }
        });
      }
      search.addEventListener('keydown', function (event) {
        if (event.key !== 'Enter') { return; }
        event.preventDefault();
        page.q = search.value;
        showRows();
      });
      showRows();
    });
  }

  function openGiftPicker() {
    openPicker({
      title: '添加养成素材',
      placeholder: '搜索素材名称或 giftId',
      load: function (q) { return api('/api/view/gifts-catalog?limit=120&q=' + encodeURIComponent(q)); },
      meta: function (data) { return '匹配 ' + data.rows.length + ' 条'; },
      render: function (rows) {
        var html = '<div class="grid">';
        rows.forEach(function (row) {
          html += tileHtml(
            thumb(row.icon, row.name, 'icon'),
            row.name,
            '#' + row.giftId,
            '<div class="row"><input data-qty type="number" min="0" value="1">'
              + '<button class="mini" data-add>添加</button></div>'
          );
        });
        return html + '</div>';
      },
      bind: function (host, rows) {
        host.querySelectorAll('[data-add]').forEach(function (button, index) {
          button.addEventListener('click', function (event) {
            var input = button.closest('.tile').querySelector('[data-qty]');
            var value = readRequiredInteger(input);
            if (value === null) { event.preventDefault(); return; }
            edit([{ op: 'gift.set', giftId: rows[index].giftId, quantity: value }]);
          });
        });
      }
    });
  }

  // ------------------------------------------------------------ 原始 JSON

  function renderRaw() {
    var epoch = renderEpoch, latestRead = 0;
    function showRead(path, draw) {
      var read = ++latestRead;
      var output = $('rawOut');
      api(path).then(function (data) {
        if (epoch === renderEpoch && read === latestRead) { draw(output, data); }
      }, function (error) {
        if (epoch === renderEpoch && read === latestRead) { output.textContent = '读取失败：' + error.message; }
      });
    }
    $('main').innerHTML = '<section class="panel"><h2>按路径读写</h2>'
      + '<p class="small">路径语法：state.gameUser.riche · state.userItemList[itemId=YELL].quantity · '
      + 'state.userQuestBattleList[questBattleId=10110151].cleared。类型必须与原值一致，否则拒绝写入。</p>'
      + '<div class="toolbar"><input type="text" id="rawPath" placeholder="state.gameUser.riche" style="max-width:520px">'
      + '<button id="rawRead">读取</button><button id="rawPreview" class="ghost">整档预览</button></div>'
      + '<div class="toolbar"><input type="text" id="rawValue" placeholder="新值，例如 99999 / \"text\" / true" style="max-width:520px">'
      + '<button id="rawWrite" class="primary">写入</button></div>'
      + '<pre class="json" id="rawOut">（读取结果显示在这里）</pre></section>';
    $('rawRead').addEventListener('click', function () {
      var path = $('rawPath').value.trim();
      if (!path) { return; }
      showRead('/api/raw?path=' + encodeURIComponent(path), function (output, data) {
        output.textContent = JSON.stringify(data.value, null, 2);
      });
    });
    $('rawWrite').addEventListener('click', function () {
      var path = $('rawPath').value.trim();
      var text = $('rawValue').value.trim();
      if (!path || !text) { fail(new Error('需要同时填写路径和值')); return; }
      var value;
      try { value = JSON.parse(text); } catch (e) { value = text; }
      edit([{ op: 'raw.set', path: path, value: value }]);
    });
    $('rawPreview').addEventListener('click', function () {
      showRead('/api/raw', function (output, data) {
        var text = JSON.stringify(data.value, null, 1);
        output.textContent = text.length > 200000 ? text.slice(0, 200000) + '\n…（截断）' : text;
      });
    });
  }

  // ------------------------------------------------------------ 打开 / 保存

  function openArchive(path) {
    return api('/api/status').then(function (status) {
      if (status.dirty && !window.confirm('当前存档「' + status.summary.label + '」有未保存的改动。放弃改动并打开所选存档？')) { return; }
      return api('/api/open', { path: path }).then(function (payload) {
        S.page = {};
        toast('已打开 ' + payload.summary.label, 'ok');
        return refreshStatus().then(function () { renderTabs(); render(); });
      });
    }).catch(fail);
  }

  function saveAs() {
    var summary = (S.status && S.status.summary) || null;
    if (!summary) { toast('请先打开一份存档', 'err'); return; }
    var stem = String(summary.path).split(/[\\/]/).pop().replace(/\.zip$/i, '') || 'magia-save';
    var suggestion = stem + '-edited-' + Date.now() + '.zip';
    function manualPath() { return window.prompt('另存为（不会覆盖原存档）', suggestion); }
    api('/api/pick', { mode: 'save', initial: summary.path, suggest: suggestion })
      .then(function (payload) {
        if (payload.path) { return payload.path; }
        return payload.available === false ? manualPath() : null;
      }, manualPath)
      .then(function (path) {
        if (!path) { return null; }
        var label = window.prompt('存档标签（≤80 字符）', summary ? summary.label : 'edited');
        if (label === null) { return null; }
        return api('/api/save', { path: path, label: label }).then(function (payload) {
          var saved = payload.saved;
          toast('已写出 ' + saved.path + '（revision ' + saved.revision + '，' + saved.parts + ' 片）', 'ok');
          $('openPath').value = saved.path;
          return refreshStatus().then(function () { return Promise.resolve(render()); });
        });
      })
      .catch(fail);
  }

  function boot() {
    renderTabs();
    // 弹窗的三个关闭入口：右上角按钮、点击遮罩、Esc。
    $('modalClose').addEventListener('click', closeModal);
    $('modal').addEventListener('click', function (event) {
      if (event.target === $('modal')) { closeModal(); }
    });
    document.addEventListener('keydown', dialogKeys);
    // 选中条目后收起选择器（委托一次，picker 重开不会叠加监听）。
    //
    // 记忆结晶的「添加」不在这里关：同一支结晶可以连着加多份，
    // 加一份就关窗会逼用户反复重开，筛选条件全部作废。
    // 那一处在点击时 preventDefault，由自己控制窗口去留。
    $('modalBody').addEventListener('click', function (event) {
      var target = event.target;
      if (event.defaultPrevented) { return; }
      if (target && target.closest && target.closest('[data-add], [data-add-chara]')) { closeModal(); }
    });

    $('btnPick').addEventListener('click', function () {
      api('/api/pick', { mode: 'open', initial: $('openPath').value.trim() }).then(function (payload) {
        if (payload.path) { $('openPath').value = payload.path; }
        else if (!payload.available) { toast('这台机器没有可用的文件对话框，请手动填路径', 'err'); }
      }).catch(fail);
    });
    $('btnOpen').addEventListener('click', function () {
      var path = $('openPath').value.trim();
      if (!path) { fail(new Error('请输入存档路径')); return; }
      openArchive(path);
    });
    $('btnSave').addEventListener('click', saveAs);
    $('btnUndo').addEventListener('click', function () {
      api('/api/undo', {}).then(function () { toast('已撤销一步', 'ok'); return refreshStatus().then(render); }).catch(fail);
    });
    $('btnDiscard').addEventListener('click', function () {
      if (!window.confirm('丢弃全部未保存改动？')) { return; }
      api('/api/discard', {}).then(function () {
        toast('已回到磁盘上的存档状态', 'ok');
        return refreshStatus().then(render);
      }).catch(fail);
    });
    window.addEventListener('hashchange', function () {
      if (suppressHash) { suppressHash = false; return; }
      applyHash();
    });
    refreshStatus().then(function (status) {
      if (status.loaded) {
        $('openPath').value = status.archive || '';
        applyHash();
      }
    }).catch(fail);
  }

  document.addEventListener('DOMContentLoaded', boot);
})();
