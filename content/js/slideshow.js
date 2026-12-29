function shuffle(photos) {
  const shuffled = [...photos];
  for (let index = shuffled.length - 1; index > 0; index--) {
    const other = Math.floor(Math.random() * (index + 1));
    [shuffled[index], shuffled[other]] = [shuffled[other], shuffled[index]];
  }

  return shuffled;
}

function orderPhotos(first, groups) {
  const selected = [first, ...groups.flatMap(({ count, photos }) =>
    shuffle(photos).slice(0, count)
  )];
  const categories = new Map();
  for (const photo of selected) {
    const category = photo.name.split("_", 1)[0];
    if (!categories.has(category)) categories.set(category, []);
    categories.get(category).push(photo);
  }

  const buckets = shuffle([...categories.values()]);
  buckets.sort((left, right) => right.length - left.length);

  // Fill alternating slots with the largest groups first to spread out repeats.
  const ordered = new Array(selected.length);
  let index = 0;
  for (const photo of buckets.flatMap(shuffle)) {
    if (index >= ordered.length) index = 1;
    ordered[index] = photo;
    index += 2;
  }

  // Rotate the loop to the fixed opener without changing which photos touch.
  const start = ordered.indexOf(first);
  return [...ordered.slice(start), ...ordered.slice(0, start)];
}

const slideshow = document.querySelector("[data-slideshow]");
const { first, groups } = JSON.parse(slideshow.dataset.slideshow);
const photos = orderPhotos(first, groups);

const pictureTemplate = document.createElement("template");
const controls = slideshow.querySelector(".slideshow-controls");
const [previous, next] = controls.querySelectorAll("button");
const status = slideshow.querySelector(".slideshow-count");
const slideshowViewport = window.matchMedia("(width >= 40rem)");

let current = 0;
let currentPicture = slideshow.querySelector("picture");
let preloadedPicture;

function createPicture(photo) {
  pictureTemplate.innerHTML = photo.picture;
  const picture = pictureTemplate.content.firstElementChild;
  picture.querySelector("img").loading = "eager";
  return picture;
}

function preloadNext(picture) {
  if (!slideshowViewport.matches || preloadedPicture) return;
  const image = picture.querySelector("img");
  function preload() {
    if (picture !== currentPicture || !slideshowViewport.matches || preloadedPicture) return;
    const nextIndex = (current + 1) % photos.length;
    const nextPicture = createPicture(photos[nextIndex]);
    nextPicture.hidden = true;
    nextPicture.querySelector("img").fetchPriority = "low";
    
    slideshow.append(nextPicture);
    preloadedPicture = nextPicture;
  }

  if (image.complete) {
    preload();
  } else {
    image.addEventListener("load", preload, { once: true });
    image.addEventListener("error", preload, { once: true });
  }
}

function showPhoto(offset) {
  current = (current + offset + photos.length) % photos.length;
  
  let picture;
  
  if (offset === 1 && preloadedPicture) {
    picture = preloadedPicture;
    picture.hidden = false;
    picture.querySelector("img").fetchPriority = "auto";
  } else {
    preloadedPicture?.remove();
    picture = createPicture(photos[current]);
  }
  
  preloadedPicture = undefined;
  currentPicture.replaceWith(picture);
  currentPicture = picture;
  
  updateCount();
  preloadNext(picture);
}

function updateCount() {
  status.textContent = `${current + 1} of ${photos.length}`;
}

if (photos.length > 1) {
  updateCount();
  status.hidden = false;
  previous.addEventListener("click", () => showPhoto(-1));
  next.addEventListener("click", () => showPhoto(1));
  controls.hidden = false;
  slideshowViewport.addEventListener("change", () => preloadNext(currentPicture));
  preloadNext(currentPicture);
}
