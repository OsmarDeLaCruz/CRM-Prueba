// Doble del SDK de Facebook, servido desde el propio sitio: la prueba no toca a Meta. Entrega primero el código y después los
// ids, que es el orden difícil, y antes un mensaje de un host parecido que el botón debe ignorar. Lo servido por
// tests/meta_alta_urls.py. Anota con qué opciones se inició y se abrió el flujo en sessionStorage, que sobrevive a la
// navegación a la bandeja (tests/test_meta_alta_js.py lo lee).
(function () {
  function mensaje(origen, datos) {
    window.dispatchEvent(new MessageEvent("message", { origin: origen, data: JSON.stringify(datos) }));
  }
  var FINISH = { type: "WA_EMBEDDED_SIGNUP", event: "FINISH" };
  window.FB = {
    init: function (opciones) { sessionStorage.setItem("prueba:fbInit", JSON.stringify(opciones)); },
    login: function (alVolver, opciones) {
      sessionStorage.setItem("prueba:fbLogin", JSON.stringify(opciones));
      mensaje("https://otrofacebook.com", Object.assign({ data: { waba_id: "666", phone_number_id: "666" } }, FINISH));
      mensaje("http://www.facebook.com", Object.assign({ data: { waba_id: "666", phone_number_id: "666" } }, FINISH));
      alVolver({ authResponse: { code: "AQBcodigodeprueba" } });
      setTimeout(function () {
        mensaje("https://www.facebook.com", Object.assign({
          data: { waba_id: "301000000000001", phone_number_id: "201000000000001", business_id: "7" }
        }, FINISH));
      }, 50);
    }
  };
  window.fbAsyncInit();
}());
