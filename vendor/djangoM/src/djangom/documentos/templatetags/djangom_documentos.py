from django import template

from djangom.documentos.pdf import acentos

register = template.Library()

register.filter("acentos_pdf", acentos)
