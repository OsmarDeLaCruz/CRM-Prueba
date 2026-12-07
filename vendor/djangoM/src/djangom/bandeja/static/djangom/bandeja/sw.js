// Service worker de referencia para Web Push: el CRM lo sirve en el alcance que quiera.
self.addEventListener("push", (evento) => {
  const datos = evento.data ? evento.data.json() : {};
  evento.waitUntil(self.registration.showNotification(datos.titulo || "Bandeja", {
    body: datos.texto || "", data: { conversacion: datos.conversacion },
  }));
});
self.addEventListener("notificationclick", (evento) => {
  evento.notification.close();
  evento.waitUntil(clients.openWindow("./" + (evento.notification.data.conversacion || "")));
});
