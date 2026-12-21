# -*- coding: utf-8 -*-

from odoo import models, fields, api
from odoo.exceptions import UserError, ValidationError
from odoo.tools.binary import BinaryBytes
from dateutil.relativedelta import relativedelta
from dateutil import tz
from datetime import datetime, timedelta
from PIL import Image, ImageDraw, ImageFont

import qrcode
import base64
import io
import textwrap
import os
import re
import requests
import logging

_logger = logging.getLogger(__name__)


class CopierCompany(models.Model):
    _name = 'copier.company'
    _description = 'Registro y gestión de máquinas multifuncionales en alquiler'
    _inherit = ['mail.thread', 'mail.activity.mixin']

    name = fields.Many2one(
        'modelos.maquinas',
        string='Máquina',
        tracking=True
    )

    secuencia = fields.Char(
        'Cotización N°',
        default='New',
        copy=False,
        required=True,
        readonly=True
    )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if not vals.get('secuencia') or vals.get('secuencia') in ('New', '/'):
                vals['secuencia'] = (
                    self.env['ir.sequence'].next_by_code('copier.company')
                    or '/'
                )

        records = super(CopierCompany, self).create(vals_list)

        # Recalcular después de crear
        for rec in records:
            extra_vals = rec._get_costos_unitarios_vals()

            if extra_vals:
                rec.with_context(
                    skip_recalc_costos=True
                ).write(extra_vals)

        return records

    def write(self, vals):
        # Evitar recalcular nuevamente durante una escritura interna.
        if self.env.context.get('skip_recalc_costos'):
            return super(CopierCompany, self).write(vals)

        res = super(CopierCompany, self).write(vals)

        for rec in self:
            extra_vals = rec._get_costos_unitarios_vals()

            if extra_vals:
                rec.with_context(
                    skip_recalc_costos=True
                ).write(extra_vals)

        return res

    imagen_id = fields.Binary(
        related='name.imagen',
        string='Imagen de la Máquina',
        attachment=True
    )

    fecha_formateada = fields.Char(
        'Fecha',
        compute='_compute_fecha_formateada',
        store=True
    )

    @api.depends('create_date')
    def _compute_fecha_formateada(self):
        meses = {
            1: 'enero',
            2: 'febrero',
            3: 'marzo',
            4: 'abril',
            5: 'mayo',
            6: 'junio',
            7: 'julio',
            8: 'agosto',
            9: 'septiembre',
            10: 'octubre',
            11: 'noviembre',
            12: 'diciembre',
        }

        lima_tz = tz.gettz('America/Lima')

        for record in self:
            if record.create_date:
                fecha_lima = record.create_date.astimezone(lima_tz)

                record.fecha_formateada = (
                    f"Lima {fecha_lima.day} de "
                    f"{meses[fecha_lima.month]} "
                    f"{fecha_lima.year}"
                )
            else:
                record.fecha_formateada = False

    def enviar_correo_propuesta(self):
        template = self.env.ref(
            'copier_company.email_template_propuesta_alquiler'
        )

        if template:
            template.send_mail(self.id, force_send=True)

            estado_enviado = self.env.ref(
                'copier_company.estado_enviado'
            )

            self.write({
                'estado_maquina_id': estado_enviado.id,
            })

    especificaciones_id = fields.Html(
        related='name.especificaciones',
        string='Especificaciones'
    )

    serie_id = fields.Char(
        string='Serie',
        tracking=True
    )

    marca_id = fields.Many2one(
        'marcas.maquinas',
        string='Marca',
        related='name.marca_id'
    )

    es_color = fields.Boolean(
        string='Es impresora color',
        default=False,
        tracking=True
    )

    tipo = fields.Selection([
        ('monocroma', 'Blanco y negro'),
        ('color', 'Color'),
    ],
        string='Tipo de impresora',
        default='monocroma',
        tracking=True
    )

    # ==========================================================
    # CLIENTE - COMPATIBILIDAD ODOO 20
    # ==========================================================

    cliente_id = fields.Many2one(
        'res.partner',
        string='Cliente',
        tracking=True
    )

    tipo_identificacion = fields.Char(
        string='Tipo de identificación',
        compute='_compute_cliente_identificacion',
        readonly=True
    )

    identificacion = fields.Char(
        string='Número de identificación',
        compute='_compute_cliente_identificacion',
        inverse='_inverse_cliente_identificacion',
        readonly=False
    )

    contacto = fields.Char(string='Contacto')
    celular = fields.Char(string='Teléfono')
    correo = fields.Char(string='Correo')

    @api.model
    def _get_pe_dni_key(self):
        """
        Obtiene la clave nativa del DNI peruano registrada
        en los identificadores adicionales de Odoo 20.
        """
        metadata = self.env[
            'res.partner'
        ]._get_all_additional_identifiers_metadata()

        for key, values in metadata.items():
            countries = values.get('countries') or []
            label = str(values.get('label') or '').upper()
            key_upper = key.upper()

            is_peru = (
                key_upper.startswith('PE_')
                or 'PE' in countries
            )

            is_dni = (
                key_upper.endswith('_DNI')
                or label == 'DNI'
                or 'DOCUMENTO NACIONAL DE IDENTIDAD' in label
            )

            if is_peru and is_dni:
                return key

        return False

    @api.model
    def _get_cliente_documento(self, partner):
        """
        Devuelve el tipo y número de identificación del cliente
        utilizando los campos nativos de Odoo 20.
        """
        if not partner:
            return False, False

        partner.ensure_one()

        if partner.vat:
            if partner.country_id.code == 'PE':
                return 'RUC', partner.vat

            return (
                partner.country_id.vat_label or 'NIF',
                partner.vat
            )

        identifiers = partner.additional_identifiers or {}

        dni_key = self._get_pe_dni_key()

        if dni_key and identifiers.get(dni_key):
            return 'DNI', identifiers[dni_key]

        metadata = self.env[
            'res.partner'
        ]._get_all_additional_identifiers_metadata()

        for key, value in identifiers.items():
            if value:
                label = metadata.get(key, {}).get('label') or key
                return str(label), value

        return False, False

    @api.depends(
        'cliente_id',
        'cliente_id.vat',
        'cliente_id.country_id',
        'cliente_id.country_id.vat_label',
        'cliente_id.additional_identifiers',
    )
    def _compute_cliente_identificacion(self):
        for record in self:
            tipo_documento, numero = record._get_cliente_documento(
                record.cliente_id
            )

            record.tipo_identificacion = tipo_documento
            record.identificacion = numero

    @api.model
    def _resolver_cliente_documento(self, numero):
        """
        Busca un contacto por RUC o DNI.

        Si no existe, crea el contacto y realiza la consulta
        de Decolecta cuando el método correspondiente está
        disponible.
        """
        numero = (numero or '').strip()

        if not numero:
            return self.env['res.partner']

        Partner = self.env['res.partner']
        peru = self.env.ref('base.pe')

        # ------------------------------------------------------
        # DNI
        # ------------------------------------------------------

        if numero.isdigit() and len(numero) == 8:
            dni_key = self._get_pe_dni_key()

            if not dni_key:
                raise UserError(
                    'No se encontró el identificador nativo DNI '
                    'para Perú. Verifique la localización peruana.'
                )

            partners = Partner.search_fetch(
                [('country_id', '=', peru.id)],
                ['additional_identifiers']
            ).filtered(
                lambda p: (
                    p.additional_identifiers or {}
                ).get(dni_key) == numero
            )

            if len(partners) > 1:
                raise UserError(
                    'Existe más de un contacto registrado con '
                    'el DNI %s.' % numero
                )

            if partners:
                return partners

            partner = Partner.create({
                'name': numero,
                'country_id': peru.id,
                'is_company': False,
                'additional_identifiers': {
                    dni_key: numero,
                },
            })

            if hasattr(partner, 'ConsultarDNI'):
                partner.ConsultarDNI(numero)

            return partner

        # ------------------------------------------------------
        # RUC
        # ------------------------------------------------------

        ruc = numero.upper()

        if ruc.startswith('PE'):
            ruc = ruc[2:]

        if ruc.isdigit() and len(ruc) == 11:
            partners = Partner.search([
                ('vat', 'in', [ruc, 'PE' + ruc]),
                ('country_id', 'in', [False, peru.id]),
            ], limit=2)

            if len(partners) > 1:
                raise UserError(
                    'Existe más de un contacto registrado con '
                    'el RUC %s.' % ruc
                )

            if partners:
                return partners

            partner = Partner.create({
                'name': ruc,
                'vat': ruc,
                'country_id': peru.id,
                'is_company': ruc.startswith('20'),
            })

            if hasattr(partner, 'ConsultarRUC'):
                partner.ConsultarRUC(ruc)

            return partner

        # ------------------------------------------------------
        # OTROS DOCUMENTOS FISCALES
        # ------------------------------------------------------

        partner = Partner.search([
            ('vat', '=', numero),
        ], limit=1)

        if partner:
            return partner

        return Partner.create({
            'name': numero,
            'vat': numero,
        })

    def _inverse_cliente_identificacion(self):
        for record in self:
            numero = (record.identificacion or '').strip()

            tipo_actual, numero_actual = (
                record._get_cliente_documento(record.cliente_id)
            )

            if numero == (numero_actual or ''):
                continue

            if not numero:
                # Conservar el cliente seleccionado.
                continue

            record.cliente_id = (
                record._resolver_cliente_documento(numero)
            )

    @api.onchange('identificacion')
    def _onchange_identificacion(self):
        if not self.identificacion:
            return

        numero = self.identificacion.strip()

        tipo_actual, numero_actual = self._get_cliente_documento(
            self.cliente_id
        )

        if numero == numero_actual:
            self.tipo_identificacion = tipo_actual
            return

        partner = self._resolver_cliente_documento(numero)

        if partner:
            self.cliente_id = partner

            tipo_documento, documento = (
                self._get_cliente_documento(partner)
            )

            self.tipo_identificacion = tipo_documento
            self.identificacion = documento

    # ==========================================================
    # UBICACIÓN
    # ==========================================================

    ubicacion = fields.Char(
        string='Ubicación',
        tracking=True
    )

    sede = fields.Char(string='Sede')
    ip_id = fields.Char(string='IP')

    # ==========================================================
    # CONFIGURACIÓN TÉCNICA
    # ==========================================================

    formato = fields.Selection([
        ('a4', 'A4'),
        ('a3', 'A3'),
    ],
        string='Formato',
        default='a4',
        tracking=True
    )

    accesorios_ids = fields.Many2many(
        'accesorios.maquinas',
        string='Accesorios'
    )

    estado_maquina_id = fields.Many2one(
        'copier.estados',
        string='Estado de la Máquina',
        default=lambda self: self.env.ref(
            'copier_company.estado_disponible'
        ).id,
        tracking=True
    )

    tipo_calculo = fields.Selection([
        ('auto', 'Cálculo Automático'),
        ('manual_sin_igv_bn', 'Monto Mensual B/N sin IGV'),
        ('manual_con_igv_bn', 'Monto Mensual B/N con IGV'),
        ('manual_sin_igv_color', 'Monto Mensual Color sin IGV'),
        ('manual_con_igv_color', 'Monto Mensual Color con IGV'),
        ('manual_sin_igv_total', 'Monto Mensual Total sin IGV'),
        ('manual_con_igv_total', 'Monto Mensual Total con IGV'),
    ],
        string='Tipo de Cálculo',
        default='auto',
        tracking=True
    )

    monto_mensual_bn = fields.Monetary(
        string='Monto Mensual B/N',
        currency_field='currency_id'
    )

    monto_mensual_color = fields.Monetary(
        string='Monto Mensual Color',
        currency_field='currency_id'
    )

    monto_mensual_total = fields.Monetary(
        string='Monto Mensual Total',
        currency_field='currency_id'
    )

    subtotal_sin_igv = fields.Monetary(
        string='Subtotal (Sin IGV)',
        compute='_compute_renta_mensual',
        currency_field='currency_id',
        store=True
    )

    monto_igv = fields.Monetary(
        string='Monto IGV',
        compute='_compute_renta_mensual',
        currency_field='currency_id',
        store=True
    )

    monto_mensual_ingresado = fields.Monetary(
        string='Monto Mensual Ingresado',
        currency_field='currency_id'
    )

    def _get_costos_unitarios_vals(self):
        """
        Devuelve los valores calculados para costo_copia_bn
        y costo_copia_color.
        """
        self.ensure_one()

        vals = {}
        rec = self

        if rec.tipo_calculo == 'auto':
            return vals

        if rec.tipo_calculo in [
            'manual_sin_igv_bn',
            'manual_con_igv_bn',
        ] and rec.volumen_mensual_bn <= 0:
            return vals

        if rec.tipo_calculo in [
            'manual_sin_igv_color',
            'manual_con_igv_color',
        ] and rec.volumen_mensual_color <= 0:
            return vals

        if rec.tipo_calculo in [
            'manual_sin_igv_total',
            'manual_con_igv_total',
        ]:
            if (
                rec.volumen_mensual_bn
                + rec.volumen_mensual_color
            ) <= 0:
                return vals

        if rec.tipo_calculo in [
            'manual_sin_igv_bn',
            'manual_con_igv_bn',
        ]:
            monto_sin_igv = rec.monto_mensual_bn

            if rec.tipo_calculo == 'manual_con_igv_bn':
                monto_sin_igv = (
                    rec.monto_mensual_bn
                    / (1 + rec.igv / 100.0)
                )

            if rec.volumen_mensual_bn > 0:
                vals['costo_copia_bn'] = (
                    monto_sin_igv / rec.volumen_mensual_bn
                )

        elif rec.tipo_calculo in [
            'manual_sin_igv_color',
            'manual_con_igv_color',
        ]:
            monto_sin_igv = rec.monto_mensual_color

            if rec.tipo_calculo == 'manual_con_igv_color':
                monto_sin_igv = (
                    rec.monto_mensual_color
                    / (1 + rec.igv / 100.0)
                )

            if rec.volumen_mensual_color > 0:
                vals['costo_copia_color'] = (
                    monto_sin_igv / rec.volumen_mensual_color
                )

        elif rec.tipo_calculo in [
            'manual_sin_igv_total',
            'manual_con_igv_total',
        ]:
            monto_sin_igv = rec.monto_mensual_total

            if rec.tipo_calculo == 'manual_con_igv_total':
                monto_sin_igv = (
                    rec.monto_mensual_total
                    / (1 + rec.igv / 100.0)
                )

            if (
                rec.volumen_mensual_bn > 0
                and rec.volumen_mensual_color == 0
            ):
                vals['costo_copia_bn'] = (
                    monto_sin_igv / rec.volumen_mensual_bn
                )

                vals['costo_copia_color'] = 0.0

            elif (
                rec.volumen_mensual_color > 0
                and rec.volumen_mensual_bn == 0
            ):
                vals['costo_copia_color'] = (
                    monto_sin_igv / rec.volumen_mensual_color
                )

                vals['costo_copia_bn'] = 0.0

            elif (
                rec.volumen_mensual_bn > 0
                and rec.volumen_mensual_color > 0
            ):
                ratio_precio = 4

                denominator = (
                    rec.volumen_mensual_bn
                    + ratio_precio * rec.volumen_mensual_color
                )

                if denominator > 0:
                    precio_bn = monto_sin_igv / denominator
                    precio_color = precio_bn * ratio_precio

                    vals['costo_copia_bn'] = precio_bn
                    vals['costo_copia_color'] = precio_color

        return vals

    @api.onchange(
        'tipo_calculo',
        'monto_mensual_bn',
        'monto_mensual_color',
        'monto_mensual_total',
        'volumen_mensual_bn',
        'volumen_mensual_color',
        'igv',
    )
    def _onchange_montos_mensuales(self):
        """
        Actualiza los costos unitarios en memoria.
        """
        for rec in self:
            vals = rec._get_costos_unitarios_vals()

            for field_name, value in vals.items():
                setattr(rec, field_name, value)

    # ==========================================================
    # SERVICIO TÉCNICO
    # ==========================================================

    def action_crear_servicio_tecnico(self):
        """
        Abrir formulario de nuevo servicio con máquina
        y datos históricos precargados.
        """
        self.ensure_one()

        cliente_mobile = (
            self.cliente_id['mobile']
            if self.cliente_id
            and 'mobile' in self.cliente_id._fields
            else False
        )

        return {
            'name': 'Nueva Solicitud de Servicio Técnico',
            'type': 'ir.actions.act_window',
            'res_model': 'copier.service.request',
            'view_mode': 'form',
            'target': 'current',
            'context': {
                'default_maquina_id': self.id,
                'default_cliente_id': self.cliente_id.id or False,
                'default_company_id': self.env.company.id,
                'default_origen_solicitud': 'interno',
                'default_prioridad': '1',
                'default_contacto': (
                    self.contacto
                    or self.cliente_id.complete_name
                    or self.cliente_id.name
                ),
                'default_correo': (
                    self.correo
                    or self.cliente_id.email
                ),
                'default_telefono_contacto': (
                    self.celular
                    or cliente_mobile
                    or self.cliente_id.phone
                ),
                'default_ubicacion': self.ubicacion,
                'default_sede': self.sede,
                'default_ip_maquina': self.ip_id,
            },
        }

    def action_print_stickers(self):
        ids = ','.join(str(x.id) for x in self)

        return {
            'type': 'ir.actions.act_url',
            'url': (
                '/stickers/print?ids=%s&per_page=6&auto_print=1'
                % ids
            ),
            'target': 'new',
        }

    def has_volumen_mensual_bn(self):
        self.ensure_one()
        return (self.volumen_mensual_bn or 0) > 0

    def has_volumen_mensual_color(self):
        self.ensure_one()
        return (self.volumen_mensual_color or 0) > 0

    def get_label_costo_bn(self):
        self.ensure_one()

        simbolo = self.currency_id.symbol or 'S/'
        monto_str = f'{self.costo_copia_bn:.3f}'

        if self.precio_bn_incluye_igv:
            return f'{simbolo} {monto_str} (incluye IGV)'

        return f'{simbolo} {monto_str} + IGV'

    def get_label_costo_color(self):
        self.ensure_one()

        simbolo = self.currency_id.symbol or 'S/'
        monto_str = f'{self.costo_copia_color:.2f}'

        if self.precio_color_incluye_igv:
            return f'{simbolo} {monto_str} (incluye IGV)'

        return f'{simbolo} {monto_str} + IGV'

    # ==========================================================
    # WHATSAPP
    # ==========================================================

    def format_phone_number(self, phone):
        if not phone:
            return False

        phone = phone.strip().replace(' ', '').replace('+', '')
        phone = re.sub('[^0-9]', '', phone)

        if not phone.startswith('51') and len(phone) == 9:
            phone = f'51{phone}'

        return phone

    def get_formatted_phones(self):
        self.ensure_one()

        cliente_mobile = (
            self.cliente_id['mobile']
            if self.cliente_id
            and 'mobile' in self.cliente_id._fields
            else False
        )

        telefonos = (
            self.celular
            or cliente_mobile
            or self.cliente_id.phone
        )

        if not telefonos:
            return False

        phones = telefonos.split(';')
        formatted_phones = []

        for phone in phones:
            formatted = self.format_phone_number(phone)

            if formatted:
                formatted_phones.append(formatted)

        return formatted_phones

    def send_whatsapp_report(self):
        self.ensure_one()

        if not self.cliente_id:
            raise UserError(
                'Debe asignar un cliente antes de enviar por WhatsApp.'
            )

        return {
            'name': 'Enviar Cotización por WhatsApp',
            'type': 'ir.actions.act_window',
            'res_model': 'whatsapp.send.quotation.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_copier_company_ids': [
                    (6, 0, self.ids)
                ],
            },
        }

    def action_send_whatsapp_multi(self):
        if not self:
            raise UserError(
                'Debe seleccionar al menos una cotización.'
            )

        sin_cliente = self.filtered(
            lambda c: not c.cliente_id
        )

        if sin_cliente:
            raise UserError(
                'Las siguientes cotizaciones no tienen '
                'cliente asignado:\n'
                + '\n'.join(sin_cliente.mapped('secuencia'))
            )

        return {
            'name': 'Enviar Cotizaciones por WhatsApp',
            'type': 'ir.actions.act_window',
            'res_model': 'whatsapp.send.quotation.wizard',
            'view_mode': 'form',
            'target': 'new',
            'context': {
                'default_copier_company_ids': [
                    (6, 0, self.ids)
                ],
            },
        }

    # ==========================================================
    # CONFIGURACIÓN DEL ALQUILER
    # ==========================================================

    fecha_inicio_alquiler = fields.Date(
        string='Fecha de Inicio del Alquiler',
        tracking=True
    )

    duracion_alquiler_id = fields.Many2one(
        'copier.duracion',
        string='Duración del Alquiler',
        default=lambda self: self.env.ref(
            'copier_company.duracion_1_año'
        ).id,
        tracking=True
    )

    fecha_fin_alquiler = fields.Date(
        string='Fecha de Fin del Alquiler',
        compute='_calcular_fecha_fin',
        store=True
    )

    currency_id = fields.Many2one(
        'res.currency',
        string='Moneda',
        default=lambda self: self.env['res.currency'].search([
            ('name', '=', 'PEN')
        ], limit=1)
    )

    costo_copia_color = fields.Monetary(
        string='Costo por Copia (Color)',
        currency_field='currency_id',
        default=0.2
    )

    costo_copia_bn = fields.Float(
        string='Costo por Copia (B/N)',
        digits=(16, 3),
        default=0.04
    )

    volumen_mensual_color = fields.Integer(
        string='Volumen Mensual (Color)'
    )

    volumen_mensual_bn = fields.Integer(
        string='Volumen Mensual (B/N)'
    )

    renta_mensual_color = fields.Monetary(
        string='Renta Mensual (Color)',
        compute='_compute_renta_mensual',
        currency_field='currency_id',
        store=True
    )

    renta_mensual_bn = fields.Monetary(
        string='Renta Mensual (B/N)',
        compute='_compute_renta_mensual',
        currency_field='currency_id',
        store=True
    )

    total_facturar_mensual = fields.Monetary(
        string='Total a Facturar Mensual',
        compute='_compute_renta_mensual',
        currency_field='currency_id',
        store=True
    )

    igv = fields.Float(
        string='IGV (%)',
        default=18.0
    )

    precio_bn_incluye_igv = fields.Boolean(
        'Precio B/N Incluye IGV',
        default=False,
        tracking=True,
        help='Si está marcado, el precio B/N ingresado ya incluye IGV'
    )

    precio_color_incluye_igv = fields.Boolean(
        'Precio Color Incluye IGV',
        default=False,
        tracking=True,
        help='Si está marcado, el precio Color ingresado ya incluye IGV'
    )

    descuento = fields.Float(
        string='Descuento (%)',
        default=0.0
    )

    dia_facturacion = fields.Integer(
        string='Día de Facturación',
        default=30
    )

    facturacion_automatica = fields.Boolean(
        'Facturación Automática',
        default=False,
        help=(
            'Si está marcado, las lecturas se facturarán '
            'automáticamente'
        )
    )

    detalles = fields.Text(
        string='Detalles técnicos'
    )

    qr_code = fields.Binary(
        string='Código QR',
        readonly=True,
        attachment=True
    )

    precio_excedente_bn = fields.Float(
        string='Precio Excedente B/N',
        digits=(16, 4),
        default=0.0,
        help=(
            'Tarifa por cada impresión B/N que exceda '
            'el volumen incluido.'
        )
    )

    precio_excedente_color = fields.Float(
        string='Precio Excedente Color',
        digits=(16, 4),
        default=0.0,
        help=(
            'Tarifa por cada impresión a color que exceda '
            'el volumen incluido.'
        )
    )

    precio_excedente_bn_incluye_igv = fields.Boolean(
        string='Excedente B/N incluye IGV',
        default=False
    )

    precio_excedente_color_incluye_igv = fields.Boolean(
        string='Excedente Color incluye IGV',
        default=False
    )

    descripcion_cotizacion_manual = fields.Text(
        string='Descripción personalizada para cotización',
        help=(
            'Si se completa, sustituye la descripción '
            'automática en el PDF.'
        )
    )

    descripcion_cotizacion_auto = fields.Text(
        string='Descripción automática para cotización',
        compute='_compute_descripcion_cotizacion',
        readonly=True
    )

    descripcion_cotizacion_final = fields.Text(
        string='Descripción para cotización',
        compute='_compute_descripcion_cotizacion',
        readonly=True
    )

    @api.depends(
        'name',
        'name.name',
        'tipo',
        'formato',
        'volumen_mensual_bn',
        'volumen_mensual_color',
        'duracion_alquiler_id',
        'duracion_alquiler_id.name',
        'precio_excedente_bn',
        'precio_excedente_color',
        'precio_excedente_bn_incluye_igv',
        'precio_excedente_color_incluye_igv',
        'descripcion_cotizacion_manual',
    )
    def _compute_descripcion_cotizacion(self):
        for rec in self:
            tipo = (
                'color'
                if rec.tipo == 'color'
                else 'blanco y negro'
            )

            formato = (rec.formato or '').upper()

            modelo = (
                rec.name.display_name
                if rec.name
                else 'Equipo multifuncional'
            )

            partes = [
                f"{modelo} · {tipo} · "
                f"formato {formato or 'no especificado'}."
            ]

            partes.append(
                f'Volumen mensual incluido: '
                f'{rec.volumen_mensual_bn or 0:,} impresiones B/N'
                + (
                    f' y {rec.volumen_mensual_color or 0:,} '
                    f'impresiones color'
                    if rec.tipo == 'color'
                    else ''
                )
                + '.'
            )

            if rec.duracion_alquiler_id:
                partes.append(
                    f'Duración del contrato: '
                    f'{rec.duracion_alquiler_id.display_name}.'
                )

            rec.descripcion_cotizacion_auto = ' '.join(partes)

            rec.descripcion_cotizacion_final = (
                rec.descripcion_cotizacion_manual.strip()
                if rec.descripcion_cotizacion_manual
                and rec.descripcion_cotizacion_manual.strip()
                else rec.descripcion_cotizacion_auto
            )

    def get_label_excedente_bn(self):
        self.ensure_one()

        simbolo = self.currency_id.symbol or 'S/'

        sufijo = (
            '(incluye IGV)'
            if self.precio_excedente_bn_incluye_igv
            else '+ IGV'
        )

        return (
            f'{simbolo} '
            f'{self.precio_excedente_bn:.4f} {sufijo}'
        )

    def get_label_excedente_color(self):
        self.ensure_one()

        simbolo = self.currency_id.symbol or 'S/'

        sufijo = (
            '(incluye IGV)'
            if self.precio_excedente_color_incluye_igv
            else '+ IGV'
        )

        return (
            f'{simbolo} '
            f'{self.precio_excedente_color:.4f} {sufijo}'
        )

    @api.onchange('tipo')
    def _onchange_tipo(self):
        if self.tipo == 'monocroma':
            self.es_color = False
            self.volumen_mensual_color = 0
        else:
            self.es_color = True

    payment_term_id = fields.Many2one(
        'account.payment.term',
        string='Términos de pago',
        help='Términos de pago para esta transacción'
    )

    # ==========================================================
    # CÁLCULO DE RENTA MENSUAL
    # ==========================================================

    @api.depends(
        'volumen_mensual_color',
        'volumen_mensual_bn',
        'costo_copia_color',
        'costo_copia_bn',
        'igv',
        'descuento',
        'tipo_calculo',
        'monto_mensual_bn',
        'monto_mensual_color',
        'monto_mensual_total',
        'precio_bn_incluye_igv',
        'precio_color_incluye_igv',
    )
    def _compute_renta_mensual(self):
        for record in self:
            if record.tipo_calculo == 'auto':

                if record.precio_bn_incluye_igv:
                    renta_bn_con_igv = (
                        record.volumen_mensual_bn
                        * record.costo_copia_bn
                    )

                    renta_bn = (
                        renta_bn_con_igv
                        / (1 + record.igv / 100)
                    )
                else:
                    renta_bn = (
                        record.volumen_mensual_bn
                        * record.costo_copia_bn
                    )

                if record.precio_color_incluye_igv:
                    renta_color_con_igv = (
                        record.volumen_mensual_color
                        * record.costo_copia_color
                    )

                    renta_color = (
                        renta_color_con_igv
                        / (1 + record.igv / 100)
                    )
                else:
                    renta_color = (
                        record.volumen_mensual_color
                        * record.costo_copia_color
                    )

            elif record.tipo_calculo in [
                'manual_sin_igv_bn',
                'manual_con_igv_bn',
            ]:

                if record.tipo_calculo == 'manual_sin_igv_bn':
                    renta_bn = record.monto_mensual_bn
                else:
                    renta_bn = (
                        record.monto_mensual_bn
                        / (1 + record.igv / 100)
                    )

                if record.precio_color_incluye_igv:
                    renta_color_con_igv = (
                        record.volumen_mensual_color
                        * record.costo_copia_color
                    )

                    renta_color = (
                        renta_color_con_igv
                        / (1 + record.igv / 100)
                    )
                else:
                    renta_color = (
                        record.volumen_mensual_color
                        * record.costo_copia_color
                    )

            elif record.tipo_calculo in [
                'manual_sin_igv_color',
                'manual_con_igv_color',
            ]:

                if record.tipo_calculo == 'manual_sin_igv_color':
                    renta_color = record.monto_mensual_color
                else:
                    renta_color = (
                        record.monto_mensual_color
                        / (1 + record.igv / 100)
                    )

                if record.precio_bn_incluye_igv:
                    renta_bn_con_igv = (
                        record.volumen_mensual_bn
                        * record.costo_copia_bn
                    )

                    renta_bn = (
                        renta_bn_con_igv
                        / (1 + record.igv / 100)
                    )
                else:
                    renta_bn = (
                        record.volumen_mensual_bn
                        * record.costo_copia_bn
                    )

            elif record.tipo_calculo in [
                'manual_sin_igv_total',
                'manual_con_igv_total',
            ]:

                if record.tipo_calculo == 'manual_sin_igv_total':
                    monto_total = record.monto_mensual_total
                else:
                    monto_total = (
                        record.monto_mensual_total
                        / (1 + record.igv / 100)
                    )

                volumen_total = (
                    record.volumen_mensual_bn
                    + record.volumen_mensual_color
                )

                if volumen_total > 0:

                    if record.precio_bn_incluye_igv:
                        costo_bn_base = (
                            record.volumen_mensual_bn
                            * record.costo_copia_bn
                            / (1 + record.igv / 100)
                        )
                    else:
                        costo_bn_base = (
                            record.volumen_mensual_bn
                            * record.costo_copia_bn
                        )

                    if record.precio_color_incluye_igv:
                        costo_color_base = (
                            record.volumen_mensual_color
                            * record.costo_copia_color
                            / (1 + record.igv / 100)
                        )
                    else:
                        costo_color_base = (
                            record.volumen_mensual_color
                            * record.costo_copia_color
                        )

                    costo_total_base = (
                        costo_bn_base + costo_color_base
                    )

                    if costo_total_base > 0:
                        factor = (
                            monto_total / costo_total_base
                        )

                        renta_bn = costo_bn_base * factor
                        renta_color = costo_color_base * factor
                    else:
                        renta_bn = monto_total
                        renta_color = 0

                else:
                    renta_bn = monto_total
                    renta_color = 0

            subtotal = renta_color + renta_bn

            descuento_valor = (
                subtotal * (record.descuento / 100.0)
            )

            subtotal_con_descuento = (
                subtotal - descuento_valor
            )

            igv_valor = (
                subtotal_con_descuento * (record.igv / 100.0)
            )

            record.renta_mensual_color = renta_color
            record.renta_mensual_bn = renta_bn
            record.subtotal_sin_igv = subtotal_con_descuento
            record.monto_igv = igv_valor

            record.total_facturar_mensual = (
                subtotal_con_descuento + igv_valor
            )

    # ==========================================================
    # FECHA DE FINALIZACIÓN
    # ==========================================================

    @api.depends(
        'fecha_inicio_alquiler',
        'duracion_alquiler_id',
    )
    def _calcular_fecha_fin(self):
        for record in self:
            if not (
                record.fecha_inicio_alquiler
                and record.duracion_alquiler_id
            ):
                record.fecha_fin_alquiler = False
                continue

            start_date = fields.Date.to_date(
                record.fecha_inicio_alquiler
            )

            duracion = record.duracion_alquiler_id.name

            if duracion == '6 Meses':
                record.fecha_fin_alquiler = (
                    start_date + relativedelta(months=+6)
                )

            elif duracion == '1 Año':
                record.fecha_fin_alquiler = (
                    start_date + relativedelta(years=+1)
                )

            elif duracion == '2 Años':
                record.fecha_fin_alquiler = (
                    start_date + relativedelta(years=+2)
                )

            else:
                record.fecha_fin_alquiler = False

    # ==========================================================
    # CÓDIGO QR Y STICKERS - ODOO 20
    # ==========================================================

    qr_code_filename = fields.Char(
        string='Nombre archivo QR',
        compute='_compute_qr_filename'
    )

    def _get_company_logo_base64(self):
        """
        Obtiene el logo de la compañía utilizando
        el nuevo manejo de binarios de Odoo 20.
        """
        try:
            company = self.env.user.company_id

            if not company.logo:
                return None

            logo_base64 = company.logo.to_base64()

            if isinstance(logo_base64, bytes):
                return logo_base64.decode('utf-8')

            return logo_base64

        except Exception as e:
            _logger.error(
                'Error obteniendo logo: %s',
                str(e)
            )

            return None

    def generar_sticker_corporativo(self, layout='horizontal'):
        self.ensure_one()

        url = (
            f'/sticker/generate/{self.id}'
            f'?layout={layout}'
        )

        return {
            'type': 'ir.actions.act_url',
            'url': url,
            'target': 'new',
        }

    def action_ver_usuarios_internos(self):
        self.ensure_one()

        return {
            'name': 'Usuarios Internos de la Máquina',
            'type': 'ir.actions.act_window',
            'res_model': 'copier.machine.user',
            'view_mode': 'list,form',
            'domain': [
                ('maquina_id', '=', self.id)
            ],
            'context': {
                'default_maquina_id': self.id,
            },
            'target': 'current',
        }

    user_count = fields.Integer(
        string='Usuarios Internos',
        compute='_compute_user_count'
    )

    def _compute_user_count(self):
        for rec in self:
            rec.user_count = self.env[
                'copier.machine.user'
            ].search_count([
                ('maquina_id', '=', rec.id),
            ])

    @api.depends('secuencia')
    def _compute_qr_filename(self):
        for record in self:
            record.qr_code_filename = (
                f'qr_code_{record.secuencia}.png'
            )

    def generar_qr_code(self):
        """
        Genera un QR limpio, sin logo en el centro,
        optimizado para lectura rápida.
        """
        base_url = self.env[
            'ir.config_parameter'
        ].sudo().get_str('web.base.url') or ''

        resampling_filter = getattr(
            Image, 'Resampling', Image
        ).LANCZOS

        for record in self:
            qr = qrcode.QRCode(
                version=1,
                error_correction=qrcode.constants.ERROR_CORRECT_M,
                box_size=10,
                border=4,
            )

            qr.add_data(
                f'{base_url}/public/equipment_menu'
                f'?copier_company_id={record.id}'
            )

            qr.make(fit=True)

            qr_img = qr.make_image(
                fill_color='black',
                back_color='white'
            ).convert('RGB')

            new_size = (
                qr_img.size[0] // 2,
                qr_img.size[1] // 2,
            )

            qr_img = qr_img.resize(
                new_size,
                resampling_filter
            )

            buffer = io.BytesIO()

            qr_img.save(
                buffer,
                format='PNG',
                optimize=True
            )

            buffer.seek(0)

            img_bytes = buffer.getvalue()

            # Odoo 20: asignación de contenido binario nativo.
            record.qr_code = BinaryBytes(img_bytes)

    # ==========================================================
    # REPORTES Y LECTURAS
    # ==========================================================

    def action_print_report(self):
        return self.env.ref(
            'copier_company.action_report_report_cotizacion_alquiler'
        ).report_action(self)

    counter_count = fields.Integer(
        string='Lecturas',
        compute='_compute_counter_count'
    )

    def _compute_counter_count(self):
        for record in self:
            record.counter_count = self.env[
                'copier.counter'
            ].search_count([
                ('maquina_id', '=', record.id),
            ])

    def action_view_counters(self):
        self.ensure_one()

        return {
            'name': 'Lecturas',
            'type': 'ir.actions.act_window',
            'res_model': 'copier.counter',
            'view_mode': 'list,form',
            'domain': [
                ('maquina_id', '=', self.id),
            ],
            'context': {
                'default_maquina_id': self.id,
            },
        }

    # ==========================================================
    # RENOVACIÓN DE CONTRATOS
    # ==========================================================

    estado_renovacion = fields.Selection([
        ('vigente', 'Contrato Vigente'),
        ('por_vencer', 'Por Vencer'),
        ('renovado', 'Renovado'),
        ('finalizado', 'Finalizado'),
    ],
        string='Estado de Renovación',
        default='vigente',
        tracking=True
    )

    dias_notificacion = fields.Integer(
        string='Días para Notificación',
        default=30,
        help=(
            'Días antes del vencimiento para comenzar '
            'las notificaciones'
        )
    )

    responsable_id = fields.Many2one(
        'res.users',
        string='Responsable de Renovación',
        tracking=True
    )

    historial_renovaciones = fields.One2many(
        'copier.renewal.history',
        'copier_id',
        string='Historial de Renovaciones'
    )

    @api.model
    def _cron_check_contract_expiration(self):
        """
        Verifica diariamente los contratos próximos
        a vencer y notifica al equipo interno.
        """
        _logger.info(
            'Iniciando verificación de contratos próximos a vencer'
        )

        hoy = fields.Date.today()

        contratos = self.search([
            ('estado_renovacion', 'in', [
                'vigente',
                'por_vencer',
            ]),
            ('fecha_fin_alquiler', '!=', False),
        ])

        _logger.info(
            'Encontrados %s contratos para revisar',
            len(contratos)
        )

        for contrato in contratos:
            try:
                dias_restantes = (
                    contrato.fecha_fin_alquiler - hoy
                ).days

                _logger.info(
                    'Contrato %s - Días restantes: %s',
                    contrato.name.name,
                    dias_restantes
                )

                if (
                    0 < dias_restantes <= contrato.dias_notificacion
                    and contrato.estado_renovacion != 'por_vencer'
                ):
                    _logger.info(
                        'Marcando contrato %s como por vencer',
                        contrato.name.name
                    )

                    contrato.estado_renovacion = 'por_vencer'

                    contrato.message_post(
                        body=f"""
                            🔔 ALERTA DE VENCIMIENTO DE CONTRATO

                            El contrato está próximo a vencer:

                            • Cliente: {contrato.cliente_id.name}
                            • Máquina: {contrato.name.name}
                            • Serie: {contrato.serie_id}
                            • Días restantes: {dias_restantes}
                            • Fecha de vencimiento:
                              {contrato.fecha_fin_alquiler}

                            Por favor, gestionar la renovación
                            del contrato.
                        """,
                        message_type='notification'
                    )

                    if contrato.responsable_id:
                        contrato._crear_actividad_renovacion(
                            contrato.responsable_id
                        )

                    else:
                        grupo_ventas = self.env.ref(
                            'sales_team.group_sale_salesman',
                            raise_if_not_found=False
                        )

                        # Odoo 20: usuarios directos e implícitos.
                        if grupo_ventas:
                            for usuario in grupo_ventas.all_user_ids:
                                contrato._crear_actividad_renovacion(
                                    usuario
                                )

                elif (
                    dias_restantes <= 0
                    and contrato.estado_renovacion != 'finalizado'
                ):
                    _logger.info(
                        'Marcando contrato %s como finalizado',
                        contrato.name.name
                    )

                    contrato.estado_renovacion = 'finalizado'

                    contrato.message_post(
                        body=(
                            '⚠️ CONTRATO VENCIDO\n'
                            'El contrato ha llegado a su '
                            'fecha de finalización.'
                        ),
                        message_type='notification'
                    )

            except Exception as e:
                _logger.error(
                    'Error procesando contrato %s: %s',
                    contrato.name.name,
                    str(e)
                )

        _logger.info(
            'Finalizada la verificación de contratos'
        )

    def _crear_actividad_renovacion(self, usuario):
        """
        Crea una actividad para la renovación del contrato.
        """
        try:
            dias_restantes = (
                self.fecha_fin_alquiler
                - fields.Date.today()
            ).days

            self.env['mail.activity'].create({
                'activity_type_id': self.env.ref(
                    'mail.mail_activity_data_todo'
                ).id,

                'summary': (
                    f'Renovación de Contrato - {self.name.name}'
                ),

                'note': f"""
                    📅 Contrato próximo a vencer

                    • Cliente: {self.cliente_id.name}
                    • Máquina: {self.name.name}
                    • Serie: {self.serie_id}
                    • Fecha de vencimiento: {self.fecha_fin_alquiler}
                    • Días restantes: {dias_restantes}

                    Por favor, gestionar la renovación del contrato.
                """,

                'user_id': usuario.id,

                'res_id': self.id,

                'res_model_id': self.env['ir.model']._get(
                    'copier.company'
                ).id,

                'date_deadline': (
                    fields.Date.today() + timedelta(days=5)
                ),
            })

            _logger.info(
                'Actividad creada para el usuario %s',
                usuario.name
            )

        except Exception as e:
            _logger.error(
                'Error creando actividad: %s',
                str(e)
            )

    def _crear_nota_vencimiento(self, dias_restantes):
        """
        Crea una nota en el chatter sobre el vencimiento próximo.
        """
        self.message_post(
            body=f"""
                🔔 ALERTA DE VENCIMIENTO DE CONTRATO

                El contrato está próximo a vencer:

                • Cliente: {self.cliente_id.name}
                • Máquina: {self.name.name}
                • Serie: {self.serie_id}
                • Días restantes: {dias_restantes}
                • Fecha de vencimiento: {self.fecha_fin_alquiler}

                Se ha creado una actividad para gestionar
                la renovación.
            """,
            message_type='notification'
        )

    def action_renovar_contrato(self):
        """
        Renueva el contrato y registra su historial.
        """
        self.ensure_one()

        _logger.info(
            'Iniciando renovación de contrato para %s',
            self.name.name
        )

        try:
            self.env['copier.renewal.history'].create({
                'copier_id': self.id,
                'fecha_anterior': self.fecha_inicio_alquiler,
                'fecha_fin_anterior': self.fecha_fin_alquiler,
                'duracion_anterior_id': self.duracion_alquiler_id.id,
                'notas': (
                    f'Renovación desde '
                    f'{self.fecha_inicio_alquiler} '
                    f'hasta {self.fecha_fin_alquiler}'
                ),
            })

            _logger.info(
                'Historial de renovación creado exitosamente'
            )

            antigua_fecha_fin = self.fecha_fin_alquiler

            self.fecha_inicio_alquiler = (
                antigua_fecha_fin + relativedelta(days=1)
            )

            self._calcular_fecha_fin()

            self.estado_renovacion = 'renovado'

            self.message_post(
                body=f"""
                    ✅ CONTRATO RENOVADO

                    Se ha renovado el contrato:

                    • Período anterior: {antigua_fecha_fin}

                    • Nuevo período:
                      {self.fecha_inicio_alquiler}
                      - {self.fecha_fin_alquiler}

                    • Duración: {self.duracion_alquiler_id.name}
                """,
                message_type='notification'
            )

            _logger.info(
                'Renovación completada exitosamente para %s',
                self.name.name
            )

            return {
                'type': 'ir.actions.client',
                'tag': 'display_notification',
                'params': {
                    'title': 'Éxito',
                    'message': (
                        'El contrato ha sido renovado exitosamente'
                    ),
                    'type': 'success',
                    'sticky': False,
                },
            }

        except Exception as e:
            _logger.error(
                'Error durante la renovación del contrato: %s',
                str(e)
            )

            raise UserError(
                f'Error al renovar el contrato: {str(e)}'
            )

    # ==========================================================
    # PRODUCTOS FACTURABLES
    # ==========================================================

    def get_precio_bn_sin_igv(self, precio):
        self.ensure_one()

        if self.precio_bn_incluye_igv:
            return precio / 1.18

        return precio

    def get_precio_color_sin_igv(self, precio):
        self.ensure_one()

        if self.precio_color_incluye_igv:
            return precio / 1.18

        return precio

    producto_facturable_bn_id = fields.Many2one(
        'product.product',
        string='Producto a Facturar B/N',
        help=(
            'Producto que se facturará para las copias '
            'en blanco y negro'
        )
    )

    producto_facturable_color_id = fields.Many2one(
        'product.product',
        string='Producto a Facturar Color',
        help=(
            'Producto que se facturará para las copias a color'
        )
    )

    producto_facturable_id = fields.Many2one(
        'product.product',
        string='Producto Principal',
        compute='_compute_producto_principal',
        help=(
            'Producto principal '
            '(B/N para monocromas, B/N para color)'
        )
    )

    @api.depends(
        'tipo',
        'producto_facturable_bn_id',
        'producto_facturable_color_id',
    )
    def _compute_producto_principal(self):
        for record in self:
            if record.tipo == 'monocroma':
                record.producto_facturable_id = (
                    record.producto_facturable_bn_id
                )

            else:
                record.producto_facturable_id = (
                    record.producto_facturable_bn_id
                    or record.producto_facturable_color_id
                )

    @api.onchange('tipo', 'es_color')
    def _onchange_tipo_producto(self):
        """
        Sugiere productos basados en el tipo de máquina.
        """
        self.producto_facturable_bn_id = False
        self.producto_facturable_color_id = False

        if self.tipo == 'monocroma':
            producto_mono = self.env[
                'product.product'
            ].search([
                '|',
                (
                    'name',
                    '=',
                    'Alquiler de Máquina Fotocopiadora Blanco y Negro'
                ),
                (
                    'name',
                    'ilike',
                    'Alquiler%Blanco%Negro'
                ),
            ], limit=1)

            if producto_mono:
                self.producto_facturable_bn_id = (
                    producto_mono.id
                )

        elif self.tipo == 'color':
            producto_bn = self.env[
                'product.product'
            ].search([
                '|',
                (
                    'name',
                    '=',
                    'Alquiler de Máquina Fotocopiadora Blanco y Negro'
                ),
                (
                    'name',
                    'ilike',
                    'Alquiler%Blanco%Negro'
                ),
            ], limit=1)

            if producto_bn:
                self.producto_facturable_bn_id = producto_bn.id

            producto_color = self.env[
                'product.product'
            ].search([
                '|',
                (
                    'name',
                    '=',
                    'Alquiler de Máquina Fotocopiadora Color'
                ),
                (
                    'name',
                    'ilike',
                    'Alquiler%Color'
                ),
            ], limit=1)

            if producto_color:
                self.producto_facturable_color_id = (
                    producto_color.id
                )

        if (
            self.tipo == 'color'
            and (
                not self.producto_facturable_bn_id
                or not self.producto_facturable_color_id
            )
        ):
            return {
                'warning': {
                    'title': 'Productos no encontrados',
                    'message': (
                        'No se encontraron todos los productos '
                        'necesarios para máquinas color. '
                        'Asegúrate de tener creados:\n'
                        '- Alquiler de Máquina Fotocopiadora '
                        'Blanco y Negro\n'
                        '- Alquiler de Máquina Fotocopiadora Color'
                    ),
                },
            }


# ==============================================================
# HISTORIAL DE RENOVACIONES
# ==============================================================

class CopierRenewalHistory(models.Model):
    _name = 'copier.renewal.history'
    _description = 'Historial de Renovaciones de Contratos'

    copier_id = fields.Many2one(
        'copier.company',
        string='Máquina',
        required=True,
        ondelete='cascade'
    )

    fecha_renovacion = fields.Date(
        string='Fecha de Renovación',
        default=fields.Date.today
    )

    fecha_anterior = fields.Date(
        string='Fecha Inicio Anterior',
        required=True
    )

    fecha_fin_anterior = fields.Date(
        string='Fecha Fin Anterior',
        required=True
    )

    duracion_anterior_id = fields.Many2one(
        'copier.duracion',
        string='Duración Anterior',
        required=True
    )

    notas = fields.Text(
        string='Notas'
    )


# ==============================================================
# REPORTE DE COTIZACIÓN DE ALQUILER
# ==============================================================

class CotizacionAlquilerReport(models.AbstractModel):
    _name = 'report.copier_company.cotizacion_view'
    _description = 'Reporte de Cotización de Alquiler'

    @api.model
    def _get_report_values(self, docids, data=None):
        """
        Prepara los valores para el reporte.
        """
        docs = self.env['copier.company'].browse(docids)

        return {
            'doc_ids': docids,
            'doc_model': 'copier.company',
            'docs': docs,
            'data': data,
            'company': self.env.company,
            'format_currency': (
                lambda amount: '{:,.2f}'.format(amount or 0.0)
            ),
            'format_number': (
                lambda number: '{:,}'.format(number or 0)
            ),
        }