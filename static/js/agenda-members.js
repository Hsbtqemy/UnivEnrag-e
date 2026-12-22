/*
 * Agenda des membres : clic sur un créneau → formulaire de création pré-rempli ;
 * glisser-déposer → déplacement immédiat, sous le nom retenu par le navigateur.
 * Le serveur reste seul juge (verrou, conflit de salle, version périmée).
 */
(function () {
  "use strict";
  const { wallClock, readConfig, postJSON, baseOptions } = window.Calendrier;
  const config = readConfig("calendar-config");
  const announcer = document.getElementById("annonce");
  const filter = document.getElementById("filtre-salle");
  const spaceFilter = document.getElementById("filtre-espace");

  function announce(message, isError) {
    announcer.textContent = message;
    announcer.classList.toggle("live--error", Boolean(isError));
  }

  function openNew(start, end) {
    const params = new URLSearchParams({ debut: wallClock(start) });
    if (end) params.set("fin", wallClock(end));
    if (filter.value && filter.value !== "aucune") params.set("salle", filter.value);
    window.location.href = `${config.newUrl}?${params}`;
  }

  async function move(info) {
    if (!config.canEdit) {
      info.revert();
      announce("Indiquez d'abord votre nom (en haut de la page) pour modifier l'agenda.", true);
      return;
    }
    const result = await postJSON(config.moveUrl.replace("/0/", `/${info.event.id}/`), {
      start: wallClock(info.event.start),
      end: wallClock(info.event.end),
      revision: info.event.extendedProps.revision,
    });
    if (!result.ok) {
      info.revert();
      announce(result.error, true);
    } else {
      let message = `« ${info.event.title} » déplacé.`;
      if (result.warnings.length) {
        const inline = result.warnings.map((w) => w.charAt(0).toLowerCase() + w.slice(1));
        message += ` Attention : ${inline.join(" ; ")}.`;
      }
      announce(message);
    }
    ec.refetchEvents();
  }

  const narrow = window.matchMedia("(max-width: 640px)").matches;
  const options = {
    // Vue liste par défaut sur téléphone (CDC §3).
    view: narrow ? "listWeek" : "timeGridWeek",
    headerToolbar: { start: "prev,next today", center: "title", end: "dayGridMonth,timeGridWeek,listWeek" },
    eventSources: [{ url: config.eventsUrl }],
    // Sans droit d'écriture (décision 22), un clic sur un créneau ne crée rien.
    selectable: config.canCreate,
    pointer: true,
    dayMaxEvents: true,
    snapDuration: "00:15:00",
    noEventsContent: "Aucun événement sur cette période.",
    eventFilter(info) {
      const props = info.event.extendedProps;
      const room = filter.value;
      if (room && (room === "aucune" ? props.roomId : String(props.roomId) !== room)) return false;
      const space = spaceFilter ? spaceFilter.value : "";
      if (space && (space === "aucun" ? props.spaceId : String(props.spaceId) !== space)) return false;
      return true;
    },
    eventContent(info) {
      const props = info.event.extendedProps;
      const title = document.createElement("span");
      title.className = "ev-title";
      title.textContent = info.event.title;
      const meta = document.createElement("span");
      meta.className = "ev-meta";
      let place = props.place;
      if (props.roomPending) place += " (en attente de validation)";
      meta.textContent = props.status === "confirmed" ? place : `${props.statusLabel} · ${place}`;
      return { domNodes: [title, meta] };
    },
    eventClick(info) {
      window.location.href = info.event.extendedProps.url;
    },
    dateClick(info) {
      if (config.canCreate) openNew(info.date, null);
    },
    select(info) {
      openNew(info.start, info.end);
    },
    eventDrop: move,
    eventResize: move,
  };
  if (config.date) options.date = config.date;

  const ec = window.EventCalendar.create(document.getElementById("calendrier"), baseOptions(options));

  // Réappliquer les filtres : la bibliothèque ne relance le rendu que si l'option change,
  // il faut donc lui passer une nouvelle fonction (la même serait ignorée).
  const refilter = () => ec.setOption("eventFilter", (info) => options.eventFilter(info));
  filter.addEventListener("change", refilter);
  if (spaceFilter) spaceFilter.addEventListener("change", refilter);

  // Filtres et options repliés sur téléphone, ouverts sur ordinateur (voir app.css, .fold).
  const folds = Array.from(document.querySelectorAll(".calendar-tools .fold"));
  const wide = window.matchMedia("(min-width: 60rem)");
  const applyWidth = () => folds.forEach((fold) => { fold.open = wide.matches; });
  applyWidth();
  wide.addEventListener("change", applyWidth);
  // Sur téléphone, un seul panneau ouvert à la fois ; Échap ou un toucher ailleurs le referme.
  folds.forEach((fold) => fold.addEventListener("toggle", () => {
    if (wide.matches || !fold.open) return;
    folds.forEach((other) => { if (other !== fold) other.open = false; });
  }));
  const closeFolds = () => { if (!wide.matches) folds.forEach((fold) => { fold.open = false; }); };
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape" || !folds.some((fold) => fold.open) || wide.matches) return;
    const open = folds.find((fold) => fold.open);
    closeFolds();
    open.querySelector("summary").focus();
  });
  document.addEventListener("click", (event) => {
    if (!folds.some((fold) => fold.contains(event.target))) closeFolds();
  });
  // Nombre de filtres actifs sur le bouton, pour qu'un filtre replié ne passe pas inaperçu.
  const activeCount = document.getElementById("filtres-actifs");
  const showActive = () => {
    const count = [filter, spaceFilter].filter((select) => select && select.value).length;
    activeCount.hidden = count === 0;
    const spoken = document.createElement("span");
    spoken.className = "visually-hidden";
    spoken.textContent = count > 1 ? " filtres actifs" : " filtre actif";
    activeCount.replaceChildren(String(count), spoken);
  };
  showActive();
  filter.addEventListener("change", showActive);
  if (spaceFilter) spaceFilter.addEventListener("change", showActive);
})();
