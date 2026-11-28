const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => [...root.querySelectorAll(selector)];
const money = amount => new Intl.NumberFormat("en-PH", {style:"currency",currency:"PHP",minimumFractionDigits:0,maximumFractionDigits:2}).format(amount);
const categories = ["Coffee", "Matcha Series", "Non-Coffee", "Frappés", "Bakehouse"];
let products = [];
// Illustrative recipe volumes in millilitres. Ice and solid toppings are outside the liquid ratio.
const baseVolumes = [
  [45,135,30], [60,155,0], [60,150,22,35], [135,65,0],
  [45,165,0], [45,115,45,0], [45,30,15,115,0], [60,150,0], [65,130,35], [45,155,40,0], [45,145,35,0], [45,150,35,0]
];
const motion = window.matchMedia("(prefers-reduced-motion: reduce)");
const studio = $("#studio");
const orderDialog = $("#order");
const pickupDialog = $("#pickup");
const narrow = window.matchMedia("(max-width: 750px)");
const canvas = $("#cup-canvas");
let renderer;
let rendererAttempted = false;
const fallbackRenderer = createPhotoRenderer($("#cup-photo"), MASTER_MARK);
let filter = "All";
let active = null;
let cart = [];
let pickup = {branch:"", time:""};
let toastTimer;
let lastProductId = "";
let studioTrigger;
let studioView = "front";
let studioSet = true;
let previousTemperature;
let ratioItem;
let cupAnimation;

let options = {};
let branches = new Map();
let pickupSlots = new Map();
let pendingOrder;
let placingOrder = false;
let lastReceipt;

function isDrink(item) {
  return item?.recipe !== undefined;
}

function escapeHTML(value) {
  return String(value).replace(/[&<>"']/g, char => ({
    "&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;"
  })[char]);
}

const revealSelector = ".catalog-intro, .shelf-section h3, .shelf-subtitle, .shelf-row, .story-photo, .story-content, .pickup-story > *";
const scrollReveals = new IntersectionObserver(entries => {
  for (const entry of entries) {
    const visible = entry.isIntersecting;
    entry.target.classList.toggle("scroll-in-view", visible);
  }
}, {rootMargin: "0px 0px -24px 0px", threshold: .07});
function observeReveals(root) {
  for (const element of $$(revealSelector, root)) {
    element.classList.add("scroll-reveal");
    if (element.getBoundingClientRect().top < innerHeight - 24 && element.getBoundingClientRect().bottom > 0) {
      element.classList.add("scroll-in-view");
    }
    scrollReveals.observe(element);
  }
}

const bakehouseGroups = [
  ["Croissants & laminated pastries", ["croissant","pistachio-croissant","almond-croissant","pain","danish","strawberry-danish","kouign-amann","roll"]],
  ["Cream puffs", ["vanilla-puff","chocolate-puff","ube-puff"]],
  ["Cakes & tiramisu", ["tiramisu","basque-cheesecake","blueberry-cheesecake"]],
  ["Cookies", ["sea-salt-cookie","chocolate-chip-cookie","ube-cookie"]]
];
const groupedPastries = new Set(bakehouseGroups.flatMap(([, ids]) => ids));
const menuQuery = $("#menu-query");

function renderCatalog() {
  if (!products.length) return;
  const words = menuQuery.value.toLowerCase().trim().split(/\s+/).filter(Boolean);
  const matching = products.filter(item => {
    const category = categories[item.category];
    if (!category || (filter !== "All" && filter !== category)) return false;
    const searchable = [item.name, item.description, category].join(" ").toLowerCase();
    return words.every(word => searchable.includes(word));
  });
  const width = narrow.matches ? 2 : 4;
  const rows = categories.map((category,index) => {
    const selected = matching.filter(item => item.category === index);
    if (!selected.length) return "";
    const byId = new Map(selected.map(item => [item.id, item]));
    const groups = category === "Bakehouse"
      ? [
          ...bakehouseGroups.map(([title, ids]) => [title, ids.map(id => byId.get(id)).filter(Boolean)]),
          ["More from the bakehouse", selected.filter(item => !groupedPastries.has(item.id))],
        ]
      : [["", selected]];
    const shelves = groups.map(([title, items]) => {
      if (!items.length) return "";
      const rows = [];
      for (let start = 0; start < items.length; start += width) {
        const row = items.slice(start, start + width);
        const cells = row.map(item => `
        <button class="shelf-item" type="button" data-product="${escapeHTML(item.id)}" aria-label="Customize ${escapeHTML(item.name)}, ${money(item.price)}">
          <span class="product-stage"><span class="product-cutout ${isDrink(item) ? "" : "bake"}">
            <img src="${IMAGES[item.id]}" alt="" decoding="async">
            ${isDrink(item) ? `<img class="product-mark" src="${MASTER_MARK}" alt="">` : ""}
          </span></span>
          <span class="product-copy"><span class="item-name">${escapeHTML(item.name)}</span><span class="item-description">${escapeHTML(item.description)}</span><span class="item-price">${money(item.price)}</span></span>
        </button>`).join("");
        rows.push(`<div class="shelf-row" style="--shelf-count:${row.length}"><div class="shelf-board" aria-hidden="true"><i></i><i></i></div>${cells}</div>`);
      }
      const markup = rows.join("");
      return title ? `<div class="shelf-group"><h4 class="shelf-subtitle">${title}</h4>${markup}</div>` : markup;
    }).join("");
    return `<section class="shelf-section" aria-label="${category}"><h3>${category}</h3>${shelves}</section>`;
  });
  const gallery = $("#catalog-rows");
  $$(revealSelector, gallery).forEach(element => scrollReveals.unobserve(element));
  gallery.innerHTML = rows.join("");
  $("#menu-search-status").textContent = matching.length
    ? matching.length + (matching.length === 1 ? " item" : " items")
    : "No items match. Try another search or category.";
  observeReveals(gallery);
}

function notify(message) {
  const toast = $("#toast");
  toast.textContent = message;
  toast.classList.add("shown");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => toast.classList.remove("shown"),3000);
}

function showModal(dialog) {
  $$("dialog[open]").filter(open => open !== dialog).forEach(open => open.close());
  if (!dialog.open) dialog.showModal();
  dialog.scrollTop = 0;
}

function studioPrice() {
  const {item,groups,value,quantity} = active;
  const delta = groups.reduce((total,key) => {
    const group = options[key];
    if (group.multi) return total + value[key].reduce((sum,index) => sum + group.values[index][1],0);
    return total + group.values[value[key]][1];
  },0);
  return (item.price + delta) * quantity;
}

function ingredientRows(item,value) {
  if (!isDrink(item)) return item.ingredients.map(name => ({name}));
  const factor = value.size === 1 ? 4/3 : 1;
  const displacement = value.temperature === 1 ? 1.15 : [1.12,1,.86][value.ice ?? 1];
  const sweetFactor = [.5,1,1.2][value.sweetness ?? 1];
  const lines = item.ingredients.flatMap((name,index) => {
    const amount = baseVolumes[item.recipe][index];
    if (name === "Ice") return [];
    if (name === "Espresso") {
      const volume = Math.round(amount * factor) + (value.shots === 1 ? 30 : 0);
      return [{key:name,name:value.shots === 2 ? "Decaf espresso" : (value.shots === 1 ? "Espresso + extra shot" : name), amount:volume}];
    }
    const liquid = name === "Whole milk" || name === "Water";
    const sweetener = ["Condensed milk","Dark muscovado","Honey","Strawberry purée","Pistachio cream","Strawberry cold foam"].includes(name);
    return [{key:name,name:name === "Whole milk" ? options.milk.values[value.milk ?? 0][0] : name,
      amount:Math.round(amount * factor * (liquid ? displacement : 1) * (sweetener ? sweetFactor : 1))}];
  });
  (value.toppings ?? []).forEach(index => {
    if (index === 2) lines.push({name:"Cookie crumble", grams:6});
    else lines.push({name:options.toppings.values[index][0],amount:index === 0 ? 25 : 12});
  });
  return lines;
}

function ingredientColor(name) {
  if (/pistachio/i.test(name)) return "#75813a";
  if (/matcha/i.test(name)) return "#62822b";
  if (/strawberr/i.test(name)) return "#c23251";
  if (/ube/i.test(name)) return "#8247b4";
  if (/espresso|cold brew|cacao|crumble/i.test(name)) return "#6a3d28";
  if (/mango|yuzu|honey|caramel|muscovado/i.test(name)) return "#b86e21";
  if (/milk/i.test(name)) return "#2349bf";
  if (/cream/i.test(name)) return "#aa8961";
  if (/water/i.test(name)) return "#4b83ae";
  return "#4967a3";
}

function renderIngredients(item,value) {
  const lines = ingredientRows(item,value);
  const total = lines.reduce((sum,line) => sum + (line.amount ?? 0),0);
  const panel = $("#ingredient-list");
  const previous = ratioItem === item.id
    ? new Map($$(".ratio-fill",panel).map(bar => [bar.dataset.key, Number(bar.dataset.share)]))
    : new Map();
  ratioItem = item.id;
  panel.classList.toggle("measured",total>0);
  $("#ingredient-basis").hidden = !total;
  $("#ingredient-basis").textContent = "Liquid ratio";
  $(".ingredient-heading h3").textContent = total ? "Ingredients & ratios" : "Ingredients";
  const animations = [];
  panel.replaceChildren(...lines.map(line => {
    const li = document.createElement("li");
    const name = document.createElement("span");
    name.textContent = line.name;
    li.append(name);
    if (line.amount !== undefined || line.grams) {
      const detail = document.createElement("span");
      detail.className = "ingredient-amount";
      detail.textContent = line.grams ? line.grams + " g" : Math.round(100 * line.amount / total) + "%";
      li.append(detail);
    }
    if (line.amount !== undefined) {
      const track = document.createElement("span");
      track.className = "ratio-track";
      track.setAttribute("aria-hidden","true");
      const fill = document.createElement("span");
      fill.className = "ratio-fill";
      const share = 100 * line.amount / total;
      const key = line.key ?? line.name;
      const initial = previous.get(key) ?? 0;
      fill.dataset.key = key;
      fill.dataset.share = share;
      fill.style.setProperty("--ratio",share + "%");
      fill.style.setProperty("--ingredient",ingredientColor(line.name));
      if (Math.abs(initial - share) > .15) animations.push([fill,initial,share]);
      track.append(fill);
      li.append(track);
    }
    return li;
  }));
  if (!motion.matches) animations.forEach(([bar,from,to],index) => {
    bar.animate([{width:from+"%"},{width:to+"%"}],{
      duration:560,delay:Math.min(index,4)*38,easing:"cubic-bezier(.2,.7,.25,1)",fill:"backwards"
    });
  });
}

function refreshStudio() {
  const {item,groups,value,quantity} = active;
  $("#studio-total").textContent = money(studioPrice());
  $("#studio-qty").value = quantity;
  $("#qty-less").disabled = quantity <= 1;
  $("#qty-more").disabled = quantity >= 12;
  $$(".choice",studio).forEach(button => {
    const key = button.dataset.option;
    const index = Number(button.dataset.index);
    const selected = options[key].multi ? value[key].includes(index) : value[key] === index;
    button.setAttribute("aria-pressed",selected);
  });
  renderIngredients(item,value);
  const drink = isDrink(item);
  if (drink && !rendererAttempted) {
    rendererAttempted = true;
    renderer = createCupRenderer(canvas, MASTER_MARK, rotating => {
      $("#rotate-cup").setAttribute("aria-pressed",rotating);
    });
  }
  const isLarge = drink && value.size === 1;
  const hot = drink && value.temperature === 1;
  const switched = previousTemperature !== undefined && previousTemperature !== hot;
  previousTemperature = hot;
  $(".option-ice",studio)?.toggleAttribute("hidden",hot);
  const guide=$(".size-guide");
  guide.hidden=!drink || studioView === "top";
  guide.dataset.selected=isLarge ? "16" : "12";
  $(".studio-visual").classList.toggle("hot-visual",hot);
  $("#model-size").textContent = drink ? (isLarge ? "16 oz selected" : "12 oz selected") : (item.chilled ? "Served chilled" : options.serving.values[value.serving][0]);
  $("#studio-tools").hidden = !drink;
  $("#rotate-cup").hidden = !renderer;
  $$(".view-button[data-view]").forEach(button => button.hidden = !renderer);
  canvas.hidden = !drink || !renderer;
  const photo = $("#model-fallback");
  photo.hidden = drink;
  $("#cup-photo").hidden = !drink || !!renderer;
  photo.src = IMAGES[item.id];
  photo.alt = item.name;
  photo.style.transform = "scale(" + (isLarge ? 1.12 : 1) + ")";
  $("#model-hint").textContent = drink ? (renderer ? "Drag to orbit and tilt · arrow keys also work" : "Photo view · 3D is unavailable in this browser") : "";
  if (drink) (renderer || fallbackRenderer).update({
    image:IMAGES[item.id], hot,
    recipe:item.recipe, large:isLarge, milk:value.milk ?? 0, shots:value.shots ?? 0,
    ice:value.ice ?? 1, sweet:value.sweetness ?? 1, foam:(value.toppings ?? []).includes(0) ? 2 : Number(item.recipe === 2),
    drizzle:(value.toppings ?? []).includes(1), crumbs:(value.toppings ?? []).includes(2)
  });
  if (switched && drink && !motion.matches) {
    cupAnimation?.cancel();
    const visual=renderer ? canvas : $("#cup-photo");
    cupAnimation=visual.animate([
      {opacity:.12,transform:"translateY(12px) scale(.955)"},
      {opacity:1,transform:"translateY(0) scale(1)"}
    ],{duration:420,easing:"cubic-bezier(.23,.8,.32,1)"});
  }
}

function openStudio(item,temperature=0) {
  studioTrigger=document.activeElement;
  const groups = item.groups;
  const value = Object.fromEntries(groups.map(key => [key, options[key].multi ? [] : (key === "ice" || key === "sweetness" ? 1 : 0)]));
  if (groups.includes("temperature")) value.temperature=temperature;
  active = {item,groups,value,quantity:1};
  previousTemperature = undefined;
  ratioItem = undefined;
  lastProductId = item.id;
  $("#studio-name").textContent = item.name;
  $("#studio-description").textContent = item.description;
  $("#studio-options").innerHTML = groups.map(key => {
    const group = options[key];
    return `<section class="option-group option-${key} ${["temperature","size","toppings"].includes(key) ? "wide" : ""}"><h3>${escapeHTML(group.label)}</h3><div class="choices">${group.values.map(([name,delta],index) =>
      `<button type="button" class="choice" data-option="${key}" data-index="${index}" aria-pressed="false"><span>${escapeHTML(name)}</span>${delta || key === "size" ? `<small>${delta ? "+" + money(delta) : "Included"}</small>` : ""}</button>`).join("")}</div></section>`;
  }).join("");
  showModal(studio);
  setView("front");
  refreshStudio();
}

function setView(view) {
  studioView=view;
  $(".size-guide").hidden = view === "top" || !active || !isDrink(active.item);
  $$(".view-button").forEach(button => button.setAttribute("aria-pressed",button.dataset.view === view));
  if (renderer) renderer.view(view);

}

function totalCost() {
  return cart.reduce((total,line) => total + line.total,0);
}

function refreshOrderCount() {
  const count = cart.reduce((total,line) => total + line.quantity,0);
  $$(".order-count").forEach(badge => {
    badge.hidden = count === 0;
    badge.textContent = count;
  });
}

function labelForLine() {
  const {item,groups,value} = active;
  return groups.filter(key => key !== "ice" || value.temperature !== 1).flatMap(key => options[key].multi ? value[key].map(index => options[key].values[index][0]) : [options[key].values[value[key]][0]])
    .filter(label => label !== "As served").concat(item.recipe === 2 ? ["Sea-salt cream in recipe"] : []).join(" · ");
}

function orderIcon(name) {
  const paths = {
    bag:'<path d="M5 8h14l1 13H4L5 8Z M9 10V6a3 3 0 0 1 6 0v4"/>',
    pin:'<path d="M19 10c0 5-7 11-7 11S5 15 5 10a7 7 0 1 1 14 0Z"/><circle cx="12" cy="10" r="2.4"/>',
    clock:'<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>',
    check:'<path d="m5 12 4 4L19 6"/>',
    arrow:'<path d="M4 12h15m-6-6 6 6-6 6"/>',
    copy:'<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2"/>'
  };
  const template = document.createElement("template");
  template.innerHTML = `<svg class="order-icon" aria-hidden="true" width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${paths[name]}</svg>`;
  return template.content.firstElementChild;
}

function orderSteps(current) {
  const steps = document.createElement("ol");
  steps.className = "checkout-steps";
  for (const [index, [icon, label]] of [["bag","Bag"],["pin","Pickup"],["check","Review"]].entries()) {
    const step = document.createElement("li");
    if (index === current) step.setAttribute("aria-current", "step");
    if (index < current) step.className = "checkout-step-done";
    step.append(orderIcon(index < current ? "check" : icon), label);
    steps.append(step);
  }
  return steps;
}

function pickupDetail(icon, label, value) {
  const detail = document.createElement("div");
  detail.className = "checkout-detail";
  const copy = document.createElement("span");
  const title = document.createElement("small");
  title.textContent = label;
  const emphasis = document.createElement("strong");
  emphasis.textContent = value;
  copy.append(title, emphasis);
  detail.append(orderIcon(icon), copy);
  return detail;
}

function renderOrder(review = false) {
  if (!cart.length && lastReceipt) {
    renderReceipt(lastReceipt);
    return;
  }
  $("#order-title").textContent = review ? "Pickup order summary" : "Your order";
  const body = $("#order-body");
  body.replaceChildren();
  if (!cart.length) {
    const empty = document.createElement("p");
    empty.className = "cart-empty";
    empty.innerHTML = '<img src="' + IMAGES.croissant + '" alt=""><strong>Your order is empty.</strong><span>Pick a drink or pastry from the shelf.</span><a class="primary" href="#menu" data-shop>Explore the menu</a>';
    body.append(empty);
    return;
  }
  body.append(orderSteps(review ? 2 : 0));
  const list = document.createElement("ul");
  list.className = "cart-list";
  cart.forEach((line,index) => {
    const row = document.createElement("li");
    row.className = "cart-row";
    const thumbnail = document.createElement("img");
    thumbnail.className = "cart-thumb";
    thumbnail.alt = "";
    thumbnail.src = line.image;
    const name = document.createElement("strong");
    name.textContent = line.quantity + " × " + line.name;
    const price = document.createElement("strong");
    price.textContent = money(line.total);
    const choice = document.createElement("p");
    choice.textContent = line.choices;
    choice.hidden = !line.choices;
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "delete-line";
    remove.dataset.remove = index;
    remove.textContent = "Remove";
    remove.setAttribute("aria-label","Remove " + line.name);
    row.append(thumbnail,name,price,choice,remove);
    list.append(row);
  });
  const total = document.createElement("p");
  total.className = "cart-view-total";
  const totalLabel = document.createElement("span");
  totalLabel.textContent = "Total · pay at pickup";
  const amount = document.createElement("span");
  amount.textContent = money(totalCost());
  total.append(totalLabel,amount);
  const next = document.createElement("button");
  next.className = "primary";
  next.type = "button";
  next.id = "continue-order";
  next.append("Continue to pickup", orderIcon("arrow"));
  const summary = document.createElement("div");
  summary.className = "cart-summary";
  summary.append(total);
  if(review){
    const details = document.createElement("div");
    details.className = "checkout-details";
    details.append(
      pickupDetail("pin", "Branch", branches.get(pickup.branch)),
      pickupDetail("clock", "Pickup time", pickupSlots.get(pickup.time))
    );
    const status = document.createElement("p");
    status.id = "checkout-status";
    status.setAttribute("role", "status");
    const place = document.createElement("button");
    place.className = "primary";
    place.type = "button";
    place.id = "place-order";
    place.append("Place pickup order", orderIcon("arrow"));
    summary.append(status, place);
    next.textContent = "Edit pickup details";
    next.className = "delete-line checkout-edit";
    summary.prepend(details);
  }
  summary.append(next);
  body.append(list,summary);
}

function openPickup(checkout) {
  if (!branches.size) {
    notify("Pickup is unavailable while the menu is offline.");
    return;
  }
  const form = $("#pickup-form");
  form.dataset.checkout = checkout ? "yes" : "no";
  $(".checkout-steps", form)?.remove();
  if (checkout) form.prepend(orderSteps(1));
  $$('input[type="radio"]',form).forEach(input => { input.checked = input.value === pickup[input.name]; });
  $("#back-to-cart").hidden = !checkout;
  $("#pickup-total").hidden = !checkout;
  $("#pickup-total").textContent = "Order total " + money(totalCost());
  $("#pickup-submit").replaceChildren(checkout ? "Review pickup order" : "Save pickup details", orderIcon("arrow"));
  showModal(pickupDialog);
}

$("#category-nav").innerHTML = ["All",...categories].map((name,index) =>
  `<button type="button" class="filter" data-filter="${name}" aria-pressed="${index === 0}">${name}</button>`).join("");
$("#category-nav").addEventListener("click",event => {
  const button = event.target.closest("[data-filter]");
  if (!button || filter === button.dataset.filter) return;
  filter = button.dataset.filter;
  $$(".filter").forEach(candidate => candidate.setAttribute("aria-pressed",candidate === button));
  renderCatalog();
  if ($(".catalog").getBoundingClientRect().top < 0) $("#menu").scrollIntoView();
});
menuQuery.addEventListener("input", renderCatalog);
$("#catalog-rows").addEventListener("click",event => {
  const button = event.target.closest("[data-product]");
  if (button) openStudio(products.find(item => item.id === button.dataset.product));
});
narrow.addEventListener("change",renderCatalog);

$("#studio-options").addEventListener("click",event => {
  const button = event.target.closest(".choice");
  if (!button || !active) return;
  const key = button.dataset.option;
  const index = Number(button.dataset.index);
  if (options[key].multi) {
    const values = active.value[key];
    active.value[key] = values.includes(index) ? values.filter(value => value !== index) : [...values,index];
  } else active.value[key] = index;
  refreshStudio();
});
$("#rotate-cup").addEventListener("click",() => {
  if (renderer) renderer.toggleSpin();
});
$("#toggle-set").addEventListener("click",() => {
  studioSet = !studioSet;
  $(".studio-visual").classList.toggle("plain-studio",!studioSet);
  $("#toggle-set").setAttribute("aria-pressed",studioSet);
});
studio.addEventListener("close",() => renderer?.stop());
const hero = $(".hero");
const heroProducts = $(".hero-products");
const film = $(".film-scene video");
const filmMotion = $(".film-motion");
let filmPaused = motion.matches;
let filmOnscreen = true;
function updateFilm() {
  const show = hero.dataset.hero === "film" && filmOnscreen && !document.hidden;
  if (show && !filmPaused) {
    if (!film.src) film.src = HERO_FILM;
    film.play().catch(() => {
      if (hero.dataset.hero === "film" && film.paused) syncFilmButton();
    });
  } else {
    film.pause();
  }
}
function syncFilmButton() {
  filmMotion.textContent = film.paused ? "Play video" : "Pause video";
  filmMotion.setAttribute("aria-pressed", !film.paused);
}
film.addEventListener("play", syncFilmButton);
film.addEventListener("pause", syncFilmButton);
film.addEventListener("error", syncFilmButton);
filmMotion.addEventListener("click", () => {
  filmPaused = !film.paused;
  updateFilm();
});
motion.addEventListener("change", event => {
  filmPaused = event.matches;
  updateFilm();
});
document.addEventListener("visibilitychange", updateFilm);
new IntersectionObserver(([entry]) => {
  filmOnscreen = entry.intersectionRatio > .08;
  updateFilm();
}, {threshold: .08}).observe(hero);
const heroPieces = {
  daylight:["spanish","croissant"],
  graphic:["ube-frappe","matcha","pain"],
  night:[],
  film:[]
};
function setHero(option) {
  hero.dataset.hero=option;
  updateFilm();
  heroProducts.replaceChildren(...heroPieces[option].map((id,index) => {
    const wrap=document.createElement("span");
    wrap.className="hero-piece hero-piece-"+index;
    const img=new Image();
    img.src=IMAGES[id];
    img.alt="";
    wrap.append(img);
    if (isDrink(products.find(item=>item.id===id))) {
      const mark=new Image();
      mark.src=MASTER_MARK;
      mark.className="hero-drink-mark";
      mark.alt="";
      wrap.append(mark);
    }
    return wrap;
  }));
  $$("[data-hero-option]").forEach(button=>button.setAttribute("aria-pressed",button.dataset.heroOption===option));
}
$(".hero-chooser").addEventListener("click",event=>{
  const button=event.target.closest("[data-hero-option]");
  if(button) setHero(button.dataset.heroOption);
});
const counterProducts = $(".counter-products");
const counterItems = [
  // Center, distance from the bottom, display width, image height.
  {id:"boxes", desktop:[17,39,16,16], phone:[17,68,26,8.5]},
  {id:"hot", desktop:[28,37,13,26], phone:[39,66,23,14], labelSide:"left"},
  {id:"pistachio-latte", desktop:[36.4,41,10.5,19], phone:[18,14.7,27,11.5], labelSide:"above"},
  {id:"spanish", desktop:[44.8,33,13.5,25.5], phone:[27,38.4,29,13], labelSide:"above"},
  {id:"mango", desktop:[55.1,36,12.1,23], phone:[65,41.6,26,13], labelSide:"above"},
  {id:"ube-frappe", desktop:[65.5,37.5,11.4,23.5], phone:[80,14,24,13], labelSide:"above"},
  {id:"strawberry-latte", desktop:[75.5,36,13.5,25], phone:[73,65.5,27,13], labelSide:"right"},
  {id:"pistachio-croissant", desktop:[27.5,24,19,17], phone:[31,59.5,40,12]},
  {id:"strawberry-danish", desktop:[73.5,25,16,16], phone:[66,58,32,11.5], labelSide:"right"},
  {id:"vanilla-puff", desktop:[58.2,20,17,20], phone:[52,27.7,30,13]},
  {id:"kouign-amann", desktop:[19,17,14,13], phone:[16,55,29,9.5]},
  {id:"croissant", desktop:[38,18,18.5,17], phone:[33,33,42,11]},
  {id:"chocolate-puff", desktop:[48.3,23.8,15,18], phone:[20,29.1,24,12]},
  {id:"blueberry-cheesecake", desktop:[67.5,14.6,13,13.5], phone:[82,26.5,28,9.5]},
  {id:"tiramisu", desktop:[81,15,15,15], phone:[51,11.5,38,11.5]}
];
const counterCatalogItem = id => products.find(item => item.id === (id === "hot" ? "seasalt" : id));
function renderCounter() {
  counterProducts.replaceChildren(...counterItems.map((item,index)=>{
  const product = counterCatalogItem(item.id);
  if (!product && item.id !== "boxes") return null;
  const title = product?.name ?? "Bakehouse";
  const action = product ? "Customize " + (item.id === "hot" ? "hot " : "") + title : "Browse Bakehouse";
  const button=document.createElement("button");
  button.type="button";
  button.className="counter-product counter-"+item.id;
  button.setAttribute("aria-label",action);
  button.dataset.counterProduct=item.id;
  button.style.setProperty("--entrance-delay", (index * 235 + 220) + "ms");
  if(item.labelSide) button.dataset.labelSide=item.labelSide;
  for (const [preset, position] of [["wide", item.desktop], ["phone", item.phone]]) {
    const [center, bottom, width, height] = position;
    button.style.setProperty("--" + preset + "-center", center + "%");
    button.style.setProperty("--" + preset + "-bottom", bottom + "%");
    button.style.setProperty("--" + preset + "-width", width + "%");
    button.style.setProperty("--" + preset + "-height", height + "svh");
  }
  const image=new Image();
  image.src=({boxes:COUNTER_BOXES,hot:COUNTER_HOT})[item.id] ?? COUNTER_PLATED[item.id] ?? IMAGES[item.id];
  image.alt="";
  button.append(image);
  const reflection = image.cloneNode();
  reflection.className = "counter-reflection";
  button.append(reflection);
  if(product && isDrink(product)){
    const mark=new Image();
    mark.src=MASTER_MARK;
    mark.className="counter-mark white";
    mark.alt="";
    button.append(mark);
  }
  if(item.id==="hot"){
    const steam=document.createElement("span");
    steam.className="counter-steam";
    steam.setAttribute("aria-hidden","true");
    button.append(steam);
  }
  const caption=document.createElement("span");
  caption.className="counter-caption";
  caption.textContent=title;
  button.append(caption);
  return button;
}).filter(Boolean));
}
counterProducts.addEventListener("click",event=>{
  const choice=event.target.closest("[data-counter-product]")?.dataset.counterProduct;
  if(!choice) return;
  if(choice==="boxes"){
    const bakehouse = $('[data-filter="Bakehouse"]');
    bakehouse.click();
    $("#menu").scrollIntoView();
    bakehouse.focus({preventScroll:true});
    return;
  }
  openStudio(counterCatalogItem(choice),Number(choice==="hot"));
});
const counterMotion = $(".counter-motion");
function setCounterMotion(paused){
  hero.classList.toggle("counter-paused",paused);
  counterMotion.setAttribute("aria-pressed",paused);
  counterMotion.textContent=paused ? "Resume motion" : "Pause motion";
  if(paused){
    hero.style.removeProperty("--window-x");
    hero.style.removeProperty("--window-y");
  }
}
setCounterMotion(motion.matches);
counterMotion.addEventListener("click",()=>setCounterMotion(!hero.classList.contains("counter-paused")));
motion.addEventListener("change",event=>setCounterMotion(event.matches));
hero.addEventListener("pointermove",event=>{
  if(hero.dataset.hero!=="night" || hero.classList.contains("counter-paused") || event.pointerType==="touch")return;
  const bounds=hero.getBoundingClientRect();
  hero.style.setProperty("--window-x",((event.clientX-bounds.left)/bounds.width-.5).toFixed(3));
  hero.style.setProperty("--window-y",((event.clientY-bounds.top)/bounds.height-.5).toFixed(3));
});
hero.addEventListener("pointerleave",()=>{
  hero.style.removeProperty("--window-x");
  hero.style.removeProperty("--window-y");
});
setHero("night");
let queuedHeroMotion = false;
function accelerateCounterEntrance(){
  if(hero.dataset.hero !== "night" || hero.classList.contains("counter-paused")) return;
  const entrances = counterProducts.getAnimations({subtree:true}).filter(animation =>
    animation.animationName === "counter-entrance" && animation.playState === "running"
  );
  const remaining = entrances.reduce((longest, animation) =>
    Math.max(longest, animation.effect.getComputedTiming().endTime - (animation.currentTime ?? 0)), 0
  );
  const rate = remaining / 300;
  for(const animation of entrances){
    if(rate > animation.playbackRate) animation.updatePlaybackRate(rate);
  }
}
function updateHeroDepth(){
  queuedHeroMotion = false;
  if(motion.matches) return;
  const height = hero.offsetHeight;
  const range = Math.max(0, Math.min(window.scrollY, height));
  hero.style.setProperty("--hero-pan", Math.round(range * .11) + "px");
  hero.style.setProperty("--scene-shift", Math.round(range * .10) + "px");
  hero.style.setProperty("--scene-distance", (range / height).toFixed(3));
}
window.addEventListener("scroll", () => {
  if(queuedHeroMotion || motion.matches) return;
  queuedHeroMotion = true;
  requestAnimationFrame(() => {
    updateHeroDepth();
    accelerateCounterEntrance();
  });
}, {passive:true});
window.addEventListener("resize", updateHeroDepth);
requestAnimationFrame(updateHeroDepth);
$("#studio-tools").addEventListener("click",event => {
  const button = event.target.closest("[data-view]");
  if (button) setView(button.dataset.view);
});
$("#qty-less").addEventListener("click",() => { if (active.quantity > 1) { active.quantity--; refreshStudio(); } });
$("#qty-more").addEventListener("click",() => { if (active.quantity < 12) { active.quantity++; refreshStudio(); } });
$("#add-order").addEventListener("click",() => {
  if (placingOrder) return;
  if (cart.length === 25) {
    notify("Your order can have up to 25 lines.");
    return;
  }
  const {item, groups, value} = active;
  const selections = Object.fromEntries(groups.filter(key => key !== "ice" || value.temperature !== 1)
    .map(key => [key, value[key]]));
  cart.push({
    productId:item.id, selections,
    name:item.name, image:active.value.temperature === 1 ? COUNTER_HOT : IMAGES[item.id],
    quantity:active.quantity, choices:labelForLine(), total:studioPrice()
  });
  refreshOrderCount();
  const name = active.item.name;
  studio.close();
  notify(name + " added. View it under Order.");
});
$$(".open-order").forEach(button => button.addEventListener("click",() => {
  renderOrder();
  showModal(orderDialog);
}));
$$(".branch-entry").forEach(button => button.addEventListener("click",() => openPickup(false)));
for (const [selector, icon] of [[".open-order","bag"],[".branch-entry","pin"]]) {
  $$(selector).forEach(button => button.prepend(orderIcon(icon)));
}
$("#order-body").addEventListener("click",event => {
  if (placingOrder) return;
  if(event.target.closest("[data-shop]")) orderDialog.close();
  if (event.target.closest("#place-order")) submitOrder();
  const remove = event.target.closest("[data-remove]");
  if (remove) {
    cart.splice(Number(remove.dataset.remove),1);
    refreshOrderCount();
    renderOrder();
    ($(".delete-line",orderDialog) ?? $(".close-dialog",orderDialog)).focus();
  }
  if (event.target.closest("#continue-order")) openPickup(true);
});
$("#back-to-cart").addEventListener("click", () => {
  renderOrder();
  showModal(orderDialog);
  $("#continue-order")?.focus();
});
$("#pickup-form").addEventListener("submit",event => {
  event.preventDefault();
  const checkout = event.currentTarget.dataset.checkout === "yes";
  const selections = new FormData(event.currentTarget);
  pickup = {branch:selections.get("branch"),time:selections.get("time")};
  $(".branch-display").replaceChildren(orderIcon("pin"), "kro. · " + branches.get(pickup.branch));
  pickupDialog.close();
  if (checkout && cart.length) {
    renderOrder(true);
    showModal(orderDialog);
  } else notify("Pickup details updated.");
});

$$(".close-dialog").forEach(button => button.addEventListener("click",() => button.closest("dialog").close()));
$$("dialog").forEach(dialog => dialog.addEventListener("click",event => {
  if (event.target !== dialog) return;
  const bounds = dialog.getBoundingClientRect();
  if (event.clientX < bounds.left || event.clientX > bounds.right || event.clientY < bounds.top || event.clientY > bounds.bottom) dialog.close();
}));
orderDialog.addEventListener("close",() => {
  if (!orderDialog.open) $("#order-title").textContent = "Your order";
});
studio.addEventListener("close",() => {
  if (!studio.open && !document.querySelector("dialog[open]")) {
    const button = studioTrigger?.isConnected ? studioTrigger : $("[data-product='" + lastProductId + "']");
    if (button) button.focus({preventScroll:true});
  }
});
for(const art of $$("[data-pickup-art]")){
  const item = art.dataset.pickupArt;
  art.src = item === "boxes" ? COUNTER_BOXES : IMAGES[item];
}
observeReveals(document);
loadStore();


async function requestJSON(path, init) {
  const response = await fetch(path, {signal:AbortSignal.timeout(12000), ...init});
  const data = await response.json();
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Review your order and try again.");
  return data;
}

function renderPickupChoices(name, choices) {
  const grid = $(`input[name="${name}"]`).closest(".pickup-grid");
  const radios = choices.map(({code, label}, index) => {
    const wrapper = document.createElement("label");
    const input = document.createElement("input");
    input.type = "radio";
    input.name = name;
    input.value = code;
    input.required = index === 0;
    const text = document.createElement("span");
    text.textContent = label;
    wrapper.append(orderIcon(name === "branch" ? "pin" : "clock"), text, input);
    return wrapper;
  });
  grid.replaceChildren(...radios);
}

async function loadStore() {
  try {
    const menu = await requestJSON("/api/v1/catalog");
    if (!menu.products.length) throw new Error("The menu is empty.");
    options = Object.fromEntries(Object.entries(menu.options).map(([code, group]) =>
      [code, {...group, values:group.values.map(([label, cents]) => [label, cents / 100])}]));
    branches = new Map(menu.branches.map(({code, name}) => [code, name]));
    pickupSlots = new Map(menu.pickup_slots.map(({code, label}) => [code, label]));
    renderPickupChoices("branch", menu.branches.map(({code, name}) => ({code, label:name})));
    renderPickupChoices("time", menu.pickup_slots.map(({code, short_label}) => ({code, label:short_label})));
    products = menu.products.map(item => ({...item, price:item.price_cents / 100}));
    menuQuery.disabled = false;
    renderCounter();
    renderCatalog();
  } catch (error) {
    const status = document.createElement("p");
    status.setAttribute("role", "status");
    status.textContent = "The menu is temporarily unavailable. ";
    const retry = document.createElement("button");
    retry.type = "button";
    retry.className = "primary";
    retry.textContent = "Try again";
    retry.addEventListener("click", () => {
      retry.disabled = true;
      loadStore();
    });
    status.append(retry);
    $("#catalog-rows").replaceChildren(status);
    console.error("Menu could not load", error);
  }
}

function renderReceipt(receipt) {
  $("#order-title").textContent = "Pickup confirmed";
  const ticket = document.createElement("div");
  ticket.className = "receipt-ticket";
  const when = new Intl.DateTimeFormat("en-PH", {
    timeZone:"Asia/Manila", dateStyle:"medium", timeStyle:"short"
  }).format(new Date(receipt.pickup_at));
  const route = document.createElement("div");
  route.className = "checkout-details";
  route.append(pickupDetail("pin", "Pickup branch", receipt.branch), pickupDetail("clock", "Pickup time", when));
  const payment = document.createElement("div");
  payment.className = "receipt-payment";
  const total = document.createElement("strong");
  total.textContent = money(receipt.total_cents / 100);
  payment.append("Pay at pickup", total);
  const collection = document.createElement("div");
  collection.className = "receipt-reference";
  const label = document.createElement("p");
  label.textContent = "Show this order reference at pickup";
  const reference = document.createElement("code");
  reference.textContent = receipt.order_id;
  const copy = document.createElement("button");
  copy.type = "button";
  copy.className = "receipt-copy";
  copy.append(orderIcon("copy"), "Copy reference");
  const copyStatus = document.createElement("span");
  copyStatus.setAttribute("role", "status");
  copyStatus.className = "receipt-copy-status";
  copy.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(receipt.order_id);
      copyStatus.textContent = "Copied";
    } catch {
      copyStatus.textContent = "Select the reference to copy it.";
    }
  });
  collection.append(label, reference, copy, copyStatus);
  const back = document.createElement("a");
  back.className = "primary receipt-back";
  back.href = "#menu";
  back.dataset.shop = "";
  back.append("Back to the shelf", orderIcon("arrow"));
  const badge = document.createElement("span");
  badge.className = "receipt-check";
  badge.append(orderIcon("check"));
  ticket.append(badge, route, payment, collection);
  $("#order-body").replaceChildren(ticket, back);
  back.focus();
}

async function submitOrder() {
  const place = $("#place-order");
  const status = $("#checkout-status");
  const payload = {
    branch:pickup.branch, slot:pickup.time,
    items:cart.map(line => ({product_id:line.productId, quantity:line.quantity, options:line.selections}))
  };
  const fingerprint = JSON.stringify(payload);
  if (pendingOrder?.fingerprint !== fingerprint) {
    pendingOrder = {fingerprint, id:crypto.randomUUID()};
  }
  placingOrder = true;
  const controls = $$("button", $("#order-body"));
  controls.forEach(button => { button.disabled = true; });
  status.textContent = "Placing your order…";
  try {
    lastReceipt = await requestJSON("/api/v1/orders", {
      method:"POST", headers:{"Content-Type":"application/json"},
      body:JSON.stringify({...payload, order_id:pendingOrder.id})
    });
    pendingOrder = undefined;
    cart = [];
    refreshOrderCount();
    renderReceipt(lastReceipt);
    showModal(orderDialog);
  } catch (error) {
    status.textContent = error instanceof TypeError || error instanceof SyntaxError || error.name === "TimeoutError"
      ? "Could not confirm your order. Try placing it again to check the same order."
      : error.message;
  } finally {
    placingOrder = false;
    controls.forEach(button => { button.disabled = false; });
    if (place.isConnected && orderDialog.open) place.focus();
  }
}
