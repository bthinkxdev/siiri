// Bring the active collection tab into view when the row scrolls sideways.
(function () {
  document.querySelectorAll('[data-coll-tabs]').forEach(function (nav) {
    var active = nav.querySelector('.is-active');
    if (active) nav.scrollLeft = active.offsetLeft - (nav.clientWidth - active.offsetWidth) / 2;
  });
})();
