// Проверка подключения скрипта: сообщение видно на вкладке Console в DevTools
console.log("Страница проекта загружена");

// Поиск элементов через document.querySelector
const heroButton = document.querySelector(".hero__button");
const featuresSection = document.querySelector("#features");
const yearElement = document.querySelector(".footer__year");

// Кнопка на первом экране прокручивает страницу к разделу «Возможности»
heroButton.addEventListener("click", function () {
  console.log("Нажата кнопка «Посмотреть возможности»");
  featuresSection.scrollIntoView({ behavior: "smooth" });
  featuresSection.focus({ preventScroll: true });
});

// Год в подвале подставляется автоматически
yearElement.textContent = new Date().getFullYear();
