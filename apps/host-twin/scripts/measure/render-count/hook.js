// Minimal stand-in for the React DevTools global hook. Installed before React loads,
// it counts commits and, per commit, which components re-rendered or mounted.
// "Re-rendered" = a function/class/forwardRef/memo fiber whose memoizedProps or
// memoizedState differs from its alternate. Subtrees whose child pointer is unchanged
// were bailed out and are skipped (same shortcut React DevTools uses).
(function () {
  var COMPONENT_TAGS = { 0: 1, 1: 1, 11: 1, 14: 1, 15: 1 };
  var RC = (window.__RC = {
    commits: 0, renders: {}, mounts: {},
    reset: function () { RC.commits = 0; RC.renders = {}; RC.mounts = {}; },
  });
  function name(f) {
    var t = f.type;
    if (!t) return "?";
    if (t.type) t = t.type;
    if (t.render) t = t.render;
    return t.displayName || t.name || "anon";
  }
  function walk(f) {
    var p = f.alternate;
    if (COMPONENT_TAGS[f.tag]) {
      var n = name(f);
      if (!p) RC.mounts[n] = (RC.mounts[n] || 0) + 1;
      else if (f.memoizedProps !== p.memoizedProps || f.memoizedState !== p.memoizedState)
        RC.renders[n] = (RC.renders[n] || 0) + 1;
    }
    if (p && f.child === p.child) return;
    for (var c = f.child; c; c = c.sibling) walk(c);
  }
  window.__REACT_DEVTOOLS_GLOBAL_HOOK__ = {
    renderers: new Map(), supportsFiber: true, isDisabled: false,
    inject: function (r) { var id = this.renderers.size + 1; this.renderers.set(id, r); return id; },
    checkDCE: function () {}, onScheduleFiberRoot: function () {},
    onCommitFiberUnmount: function () {}, onPostCommitFiberRoot: function () {},
    onCommitFiberRoot: function (id, root) {
      RC.commits++;
      try { walk(root.current); } catch (e) { RC.err = String(e); }
    },
  };
})();
