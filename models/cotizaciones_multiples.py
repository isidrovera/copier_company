# -*- coding: utf-8 -*-

from odoo import models, fields, api
from odoo.exceptions import UserError, ValidationError
from dateutil.relativedelta import relativedelta

import logging

_logger = logging.getLogger(__name__)


class CopierQuotation(models.Model):
    """
    Modelo principal para cotizaciones con múltiples equipos
    y modalidades de pago.
    """
    _name = 'copier.quotation'
    _description = 'Cotización de Alquiler de Equipos'
    _inherit = ['mail.thread', 'mail.activity.mixin']

    # ==========================================================
    # INFORMACIÓN BÁSICA
    # ==========================================================

    name = fields.Char(
        'Número de Cotización',
        default='New',
        copy=False,
        required=True,
        readonly=True
    )

    fecha_cotizacion = fields.Date(
        'Fecha de Cotización',
        default=fields.Date.context_today,
        required=True,
        tracking=True
    )

    @api.model_create_multi
    def create(self, vals_list):
        for vals in vals_list:
            if vals.get('name', 'New') == 'New':
                vals['name'] = (
                    self.env['ir.sequence'].next_by_code(
                        'copier.quotation'
                    ) or 'COT/0001'
                )

        return super().create(vals_list)

    # ==========================================================
    # CLIENTE - COMPATIBILIDAD ODOO 20
    # ==========================================================

    cliente_id = fields.Many2one(
        'res.partner',
        string='Cliente',
        required=True,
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

    contacto = fields.Char(
        'Persona de Contacto'
    )

    telefono = fields.Char(
        'Teléfono'
    )

    email = fields.Char(
        'Email'
    )

    @api.depends(
        'cliente_id',
        'cliente_id.vat',
        'cliente_id.country_id',
        'cliente_id.country_id.vat_label',
        'cliente_id.additional_identifiers',
    )
    def _compute_cliente_identificacion(self):
        """
        Obtiene el documento del cliente utilizando los métodos
        centralizados del modelo copier.company.
        """
        CopierCompany = self.env['copier.company']

        for record in self:
            tipo_documento, numero_documento = (
                CopierCompany._get_cliente_documento(
                    record.cliente_id
                )
            )

            record.tipo_identificacion = tipo_documento
            record.identificacion = numero_documento

    def _inverse_cliente_identificacion(self):
        """
        Actualiza el documento del cliente seleccionado cuando
        se modifica desde la cotización.

        Mantiene el comportamiento editable del campo relacionado
        de la versión anterior, utilizando los identificadores
        nativos de Odoo 20.
        """
        CopierCompany = self.env['copier.company']

        for record in self:
            partner = record.cliente_id

            if not partner:
                continue

            numero = (record.identificacion or '').strip()

            tipo_actual, numero_actual = (
                CopierCompany._get_cliente_documento(partner)
            )

            if numero == (numero_actual or ''):
                continue

            identifiers = dict(
                partner.additional_identifiers or {}
            )

            dni_key = CopierCompany._get_pe_dni_key()

            # Si el documento actual está almacenado en VAT,
            # conservar el comportamiento del campo original.
            if partner.vat:
                partner.write({
                    'vat': numero or False,
                })
                continue

            # Actualización de DNI existente.
            if (
                tipo_actual == 'DNI'
                and dni_key
            ):
                if numero:
                    if not numero.isdigit() or len(numero) != 8:
                        raise ValidationError(
                            'El DNI debe contener exactamente '
                            '8 dígitos numéricos.'
                        )

                    identifiers[dni_key] = numero
                else:
                    identifiers.pop(dni_key, None)

                partner.write({
                    'additional_identifiers': identifiers,
                })

                continue

            # Actualización de otro identificador adicional.
            existing_key = next(
                (
                    key
                    for key, value in identifiers.items()
                    if value and value == numero_actual
                ),
                False
            )

            if existing_key:
                if numero:
                    identifiers[existing_key] = numero
                else:
                    identifiers.pop(existing_key, None)

                partner.write({
                    'additional_identifiers': identifiers,
                })

                continue

            # Contacto peruano sin documento registrado:
            # identificar un DNI por sus ocho dígitos.
            if (
                partner.country_id.code == 'PE'
                and numero.isdigit()
                and len(numero) == 8
            ):
                if not dni_key:
                    raise UserError(
                        'No se encontró el identificador nativo '
                        'DNI para Perú. Verifique la localización '
                        'peruana.'
                    )

                identifiers[dni_key] = numero

                partner.write({
                    'additional_identifiers': identifiers,
                })

            else:
                partner.write({
                    'vat': numero or False,
                })

    # ==========================================================
    # UBICACIÓN
    # ==========================================================

    direccion = fields.Text(
        'Dirección de Instalación'
    )

    sede = fields.Char(
        'Sede/Sucursal'
    )

    # ==========================================================
    # ESTADO DE LA COTIZACIÓN
    # ==========================================================

    estado = fields.Selection([
        ('borrador', 'Borrador'),
        ('enviado', 'Enviado'),
        ('aprobado', 'Aprobado'),
        ('rechazado', 'Rechazado'),
        ('convertido', 'Convertido a Contrato'),
    ],
        string='Estado',
        default='borrador',
        tracking=True
    )

    # ==========================================================
    # LÍNEAS DE EQUIPOS
    # ==========================================================

    linea_equipos_ids = fields.One2many(
        'copier.quotation.line',
        'quotation_id',
        string='Equipos Cotizados',
        copy=True
    )

    # ==========================================================
    # MODALIDAD DE PAGO
    # ==========================================================

    modalidad_pago_id = fields.Many2one(
        'copier.payment.mode',
        string='Modalidad de Pago',
        required=True,
        tracking=True
    )

    # ==========================================================
    # FECHAS DEL CONTRATO
    # ==========================================================

    fecha_inicio_propuesta = fields.Date(
        'Fecha Inicio Propuesta'
    )

    duracion_contrato_id = fields.Many2one(
        'copier.duracion',
        string='Duración del Contrato',
        default=lambda self: self.env.ref(
            'copier_company.duracion_1_año',
            raise_if_not_found=False
        ).id if self.env.ref(
            'copier_company.duracion_1_año',
            raise_if_not_found=False
        ) else False
    )

    fecha_fin_propuesta = fields.Date(
        'Fecha Fin Propuesta',
        compute='_compute_fecha_fin',
        store=True
    )

    @api.depends(
        'fecha_inicio_propuesta',
        'duracion_contrato_id',
    )
    def _compute_fecha_fin(self):
        for record in self:
            if (
                record.fecha_inicio_propuesta
                and record.duracion_contrato_id
            ):
                start_date = record.fecha_inicio_propuesta
                duracion = record.duracion_contrato_id.name

                if duracion == '6 Meses':
                    record.fecha_fin_propuesta = (
                        start_date + relativedelta(months=+6)
                    )

                elif duracion == '1 Año':
                    record.fecha_fin_propuesta = (
                        start_date + relativedelta(years=+1)
                    )

                elif duracion == '2 Años':
                    record.fecha_fin_propuesta = (
                        start_date + relativedelta(years=+2)
                    )

                else:
                    record.fecha_fin_propuesta = False

            else:
                record.fecha_fin_propuesta = False

    # ==========================================================
    # CONFIGURACIÓN FINANCIERA
    # ==========================================================

    currency_id = fields.Many2one(
        'res.currency',
        string='Moneda',
        default=lambda self: self.env['res.currency'].search([
            ('name', '=', 'PEN'),
        ], limit=1)
    )

    descuento_general = fields.Float(
        'Descuento General (%)',
        default=0.0
    )

    igv = fields.Float(
        'IGV (%)',
        default=18.0
    )

    # ==========================================================
    # TOTALES MENSUALES
    # ==========================================================

    subtotal_mensual = fields.Monetary(
        'Subtotal Mensual',
        compute='_compute_totales',
        store=True,
        currency_field='currency_id'
    )

    descuento_mensual = fields.Monetary(
        'Descuento Mensual',
        compute='_compute_totales',
        store=True,
        currency_field='currency_id'
    )

    subtotal_con_descuento_mensual = fields.Monetary(
        'Subtotal Mensual c/Desc',
        compute='_compute_totales',
        store=True,
        currency_field='currency_id'
    )

    igv_mensual = fields.Monetary(
        'IGV Mensual',
        compute='_compute_totales',
        store=True,
        currency_field='currency_id'
    )

    total_mensual = fields.Monetary(
        'Total Mensual',
        compute='_compute_totales',
        store=True,
        currency_field='currency_id'
    )

    # ==========================================================
    # TOTALES POR MODALIDAD DE PAGO
    # ==========================================================

    subtotal_modalidad = fields.Monetary(
        'Subtotal por Modalidad',
        compute='_compute_totales',
        store=True,
        currency_field='currency_id'
    )

    descuento_modalidad = fields.Monetary(
        'Descuento por Modalidad',
        compute='_compute_totales',
        store=True,
        currency_field='currency_id'
    )

    descuento_total = fields.Monetary(
        'Descuento Total',
        compute='_compute_totales',
        store=True,
        currency_field='currency_id'
    )

    subtotal_final = fields.Monetary(
        'Subtotal Final',
        compute='_compute_totales',
        store=True,
        currency_field='currency_id'
    )

    igv_final = fields.Monetary(
        'IGV Final',
        compute='_compute_totales',
        store=True,
        currency_field='currency_id'
    )

    total_por_modalidad = fields.Monetary(
        'Total por Modalidad',
        compute='_compute_totales',
        store=True,
        currency_field='currency_id'
    )

    total_anual = fields.Monetary(
        'Total Anual',
        compute='_compute_totales',
        store=True,
        currency_field='currency_id'
    )

    @api.depends(
        'linea_equipos_ids.subtotal_linea',
        'descuento_general',
        'igv',
        'modalidad_pago_id',
    )
    def _compute_totales(self):
        for record in self:

            # 1. Calcular totales mensuales base.
            subtotal_mensual = sum(
                record.linea_equipos_ids.mapped(
                    'subtotal_linea'
                )
            )

            # 2. Aplicar descuento general mensual.
            descuento_mensual = (
                subtotal_mensual
                * (record.descuento_general / 100.0)
            )

            subtotal_con_descuento_mensual = (
                subtotal_mensual - descuento_mensual
            )

            # 3. Calcular IGV mensual.
            igv_mensual = (
                subtotal_con_descuento_mensual
                * (record.igv / 100.0)
            )

            total_mensual = (
                subtotal_con_descuento_mensual
                + igv_mensual
            )

            # Asignar valores mensuales.
            record.subtotal_mensual = subtotal_mensual

            record.descuento_mensual = descuento_mensual

            record.subtotal_con_descuento_mensual = (
                subtotal_con_descuento_mensual
            )

            record.igv_mensual = igv_mensual

            record.total_mensual = total_mensual

            # 4. Calcular según modalidad de pago.
            if record.modalidad_pago_id:

                frecuencia = (
                    record.modalidad_pago_id.frecuencia_meses
                )

                subtotal_modalidad = (
                    subtotal_con_descuento_mensual
                    * frecuencia
                )

                # Aplicar descuento por modalidad de pago.
                descuento_modalidad = (
                    subtotal_modalidad
                    * (
                        record.modalidad_pago_id.descuento_porcentaje
                        / 100.0
                    )
                )

                subtotal_final = (
                    subtotal_modalidad
                    - descuento_modalidad
                )

                # Calcular IGV final.
                igv_final = (
                    subtotal_final * (record.igv / 100.0)
                )

                total_por_modalidad = (
                    subtotal_final + igv_final
                )

                record.subtotal_modalidad = (
                    subtotal_modalidad
                )

                record.descuento_modalidad = (
                    descuento_modalidad
                )

                record.descuento_total = (
                    descuento_mensual * frecuencia
                    + descuento_modalidad
                )

                record.subtotal_final = subtotal_final

                record.igv_final = igv_final

                record.total_por_modalidad = (
                    total_por_modalidad
                )

                record.total_anual = total_mensual * 12

            else:

                record.subtotal_modalidad = (
                    subtotal_con_descuento_mensual
                )

                record.descuento_modalidad = 0

                record.descuento_total = descuento_mensual

                record.subtotal_final = (
                    subtotal_con_descuento_mensual
                )

                record.igv_final = igv_mensual

                record.total_por_modalidad = total_mensual

                record.total_anual = total_mensual * 12

    # ==========================================================
    # DESCRIPCIÓN COMERCIAL
    # ==========================================================

    descripcion_cotizacion_manual = fields.Text(
        string='Presentación comercial personalizada',
        help=(
            'Texto opcional que reemplaza '
            'la presentación automática del PDF.'
        )
    )

    descripcion_cotizacion_auto = fields.Text(
        string='Presentación comercial automática',
        compute='_compute_descripcion_comercial'
    )

    descripcion_cotizacion_final = fields.Text(
        string='Presentación comercial final',
        compute='_compute_descripcion_comercial'
    )

    @api.depends(
        'linea_equipos_ids',
        'linea_equipos_ids.equipo_id',
        'linea_equipos_ids.cantidad',
        'duracion_contrato_id',
        'duracion_contrato_id.name',
        'modalidad_pago_id',
        'modalidad_pago_id.name',
        'descripcion_cotizacion_manual',
    )
    def _compute_descripcion_comercial(self):
        for rec in self:
            equipos = sum(
                rec.linea_equipos_ids.mapped('cantidad')
            )

            partes = [
                f'Propuesta de alquiler de '
                f'{equipos} equipo(s) multifuncional(es).'
            ]

            if rec.duracion_contrato_id:
                partes.append(
                    f'Plazo: '
                    f'{rec.duracion_contrato_id.display_name}.'
                )

            if rec.modalidad_pago_id:
                partes.append(
                    f'Modalidad de pago: '
                    f'{rec.modalidad_pago_id.display_name}.'
                )

            rec.descripcion_cotizacion_auto = ' '.join(partes)

            rec.descripcion_cotizacion_final = (
                rec.descripcion_cotizacion_manual.strip()
                if rec.descripcion_cotizacion_manual
                and rec.descripcion_cotizacion_manual.strip()
                else rec.descripcion_cotizacion_auto
            )

    # ==========================================================
    # VALIDEZ DE COTIZACIÓN
    # ==========================================================

    validez_dias = fields.Integer(
        'Validez de la Cotización (días)',
        default=30
    )

    fecha_vencimiento = fields.Date(
        'Fecha de Vencimiento',
        compute='_compute_fecha_vencimiento',
        store=True
    )

    @api.depends(
        'fecha_cotizacion',
        'validez_dias',
    )
    def _compute_fecha_vencimiento(self):
        for record in self:
            if (
                record.fecha_cotizacion
                and record.validez_dias
            ):
                record.fecha_vencimiento = (
                    record.fecha_cotizacion
                    + relativedelta(days=record.validez_dias)
                )

            else:
                record.fecha_vencimiento = False

    # ==========================================================
    # OBSERVACIONES
    # ==========================================================

    observaciones = fields.Html(
        'Observaciones y Condiciones'
    )

    # ==========================================================
    # MÉTODOS DE ACCIÓN
    # ==========================================================

    def action_enviar_cotizacion(self):
        """
        Cambia el estado de la cotización a enviado.
        """
        self.estado = 'enviado'
        return True

    def action_aprobar_cotizacion(self):
        """
        Aprueba la cotización.
        """
        self.estado = 'aprobado'
        return True

    def action_convertir_contratos(self):
        """
        Convierte cada línea de equipo en un contrato individual.
        """
        self.ensure_one()

        contratos_creados = []

        for linea in self.linea_equipos_ids:

            contrato = self.env['copier.company'].create({
                'name': linea.equipo_id.id,

                'cliente_id': self.cliente_id.id,

                'contacto': self.contacto,

                'celular': self.telefono,

                'correo': self.email,

                'ubicacion': self.direccion,

                'sede': self.sede,

                'tipo': linea.tipo_equipo,

                'volumen_mensual_bn': (
                    linea.volumen_mensual_bn
                ),

                'volumen_mensual_color': (
                    linea.volumen_mensual_color
                ),

                'costo_copia_bn': linea.precio_bn,

                'costo_copia_color': linea.precio_color,

                'precio_bn_incluye_igv': (
                    linea.precio_bn_incluye_igv
                ),

                'precio_color_incluye_igv': (
                    linea.precio_color_incluye_igv
                ),

                'precio_excedente_bn': (
                    linea.precio_excedente_bn
                ),

                'precio_excedente_color': (
                    linea.precio_excedente_color
                ),

                'precio_excedente_bn_incluye_igv': (
                    linea.precio_excedente_bn_incluye_igv
                ),

                'precio_excedente_color_incluye_igv': (
                    linea.precio_excedente_color_incluye_igv
                ),

                'descripcion_cotizacion_manual': (
                    linea.descripcion_cotizacion_manual
                ),

                'fecha_inicio_alquiler': (
                    self.fecha_inicio_propuesta
                ),

                'duracion_alquiler_id': (
                    self.duracion_contrato_id.id
                ),

                'descuento': self.descuento_general,

                'igv': self.igv,

                'cotizacion_origen_id': self.id,

                'observaciones_contrato': (
                    f'Generado desde cotización {self.name} '
                    f'- Línea {linea.sequence}'
                ),
            })

            contratos_creados.append(contrato.id)

        self.estado = 'convertido'

        return {
            'name': 'Contratos Generados',
            'type': 'ir.actions.act_window',
            'res_model': 'copier.company',
            'view_mode': 'list,form',
            'domain': [
                ('id', 'in', contratos_creados),
            ],
            'context': {
                'create': False,
            },
        }


# ==============================================================
# LÍNEAS DE COTIZACIÓN
# ==============================================================

class CopierQuotationLine(models.Model):
    """
    Líneas de equipos en la cotización.
    """
    _name = 'copier.quotation.line'
    _description = 'Línea de Equipo en Cotización'
    _order = 'sequence, id'

    quotation_id = fields.Many2one(
        'copier.quotation',
        string='Cotización',
        required=True,
        ondelete='cascade'
    )

    sequence = fields.Integer(
        'Secuencia',
        default=10
    )

    # ==========================================================
    # INFORMACIÓN DEL EQUIPO
    # ==========================================================

    equipo_id = fields.Many2one(
        'modelos.maquinas',
        string='Modelo de Equipo',
        required=True
    )

    marca_id = fields.Many2one(
        related='equipo_id.marca_id',
        string='Marca',
        readonly=True
    )

    imagen_equipo = fields.Binary(
        related='equipo_id.imagen',
        string='Imagen',
        readonly=True
    )

    especificaciones = fields.Html(
        related='equipo_id.especificaciones',
        string='Especificaciones',
        readonly=True
    )

    # ==========================================================
    # CONFIGURACIÓN DEL EQUIPO
    # ==========================================================

    tipo_equipo = fields.Selection([
        ('monocroma', 'Blanco y Negro'),
        ('color', 'Color'),
    ],
        string='Tipo',
        required=True,
        default='monocroma'
    )

    formato = fields.Selection([
        ('a4', 'A4'),
        ('a3', 'A3'),
    ],
        string='Formato',
        default='a4'
    )

    cantidad = fields.Integer(
        'Cantidad de Equipos',
        default=1,
        required=True
    )

    # ==========================================================
    # VOLÚMENES MENSUALES
    # ==========================================================

    volumen_mensual_bn = fields.Integer(
        'Volumen Mensual B/N'
    )

    volumen_mensual_color = fields.Integer(
        'Volumen Mensual Color'
    )

    # ==========================================================
    # PRECIOS UNITARIOS
    # ==========================================================

    precio_bn = fields.Float(
        'Precio por Copia B/N',
        digits=(16, 4),
        default=0.04
    )

    precio_color = fields.Float(
        'Precio por Copia Color',
        digits=(16, 4),
        default=0.20
    )

    # ==========================================================
    # TARIFAS POR EXCEDENTES
    # ==========================================================

    precio_excedente_bn = fields.Float(
        'Excedente B/N por copia',
        digits=(16, 4),
        default=0.0
    )

    precio_excedente_color = fields.Float(
        'Excedente Color por copia',
        digits=(16, 4),
        default=0.0
    )

    precio_bn_incluye_igv = fields.Boolean(
        'Precio B/N incluye IGV',
        default=False
    )

    precio_color_incluye_igv = fields.Boolean(
        'Precio Color incluye IGV',
        default=False
    )

    precio_excedente_bn_incluye_igv = fields.Boolean(
        'Excedente B/N incluye IGV',
        default=False
    )

    precio_excedente_color_incluye_igv = fields.Boolean(
        'Excedente Color incluye IGV',
        default=False
    )

    # ==========================================================
    # DESCRIPCIÓN DE EQUIPOS
    # ==========================================================

    descripcion_cotizacion_manual = fields.Text(
        'Descripción personalizada del equipo',
        help=(
            'Opcional; si se rellena reemplaza '
            'la descripción automática.'
        )
    )

    descripcion_cotizacion_auto = fields.Text(
        'Descripción automática del equipo',
        compute='_compute_descripcion_cotizacion_linea'
    )

    descripcion_cotizacion_final = fields.Text(
        'Descripción final del equipo',
        compute='_compute_descripcion_cotizacion_linea'
    )

    @api.depends(
        'equipo_id',
        'equipo_id.name',
        'tipo_equipo',
        'formato',
        'cantidad',
        'volumen_mensual_bn',
        'volumen_mensual_color',
        'descripcion_cotizacion_manual',
    )
    def _compute_descripcion_cotizacion_linea(self):
        for line in self:

            nombre = (
                line.equipo_id.display_name
                if line.equipo_id
                else 'Multifuncional'
            )

            tipo = (
                'color'
                if line.tipo_equipo == 'color'
                else 'blanco y negro'
            )

            volumen = (
                f'{line.volumen_mensual_bn or 0:,} B/N'
            )

            if line.tipo_equipo == 'color':
                volumen += (
                    f' y {line.volumen_mensual_color or 0:,} color'
                )

            line.descripcion_cotizacion_auto = (
                f'{nombre}. Equipo {tipo}, '
                f'formato {(line.formato or "").upper()}, '
                f'cantidad {line.cantidad}, '
                f'volumen mensual incluido {volumen} impresiones.'
            )

            line.descripcion_cotizacion_final = (
                line.descripcion_cotizacion_manual.strip()
                if line.descripcion_cotizacion_manual
                and line.descripcion_cotizacion_manual.strip()
                else line.descripcion_cotizacion_auto
            )

    # ==========================================================
    # ETIQUETAS DE PRECIOS PARA REPORTES
    # ==========================================================

    def get_label_precio_bn(self):
        self.ensure_one()

        sufijo = (
            '(incluye IGV)'
            if self.precio_bn_incluye_igv
            else '+ IGV'
        )

        return (
            f'{self.currency_id.symbol or "S/"} '
            f'{self.precio_bn:.4f} {sufijo}'
        )

    def get_label_precio_color(self):
        self.ensure_one()

        sufijo = (
            '(incluye IGV)'
            if self.precio_color_incluye_igv
            else '+ IGV'
        )

        return (
            f'{self.currency_id.symbol or "S/"} '
            f'{self.precio_color:.4f} {sufijo}'
        )

    def get_label_excedente_bn(self):
        self.ensure_one()

        sufijo = (
            '(incluye IGV)'
            if self.precio_excedente_bn_incluye_igv
            else '+ IGV'
        )

        return (
            f'{self.currency_id.symbol or "S/"} '
            f'{self.precio_excedente_bn:.4f} {sufijo}'
        )

    def get_label_excedente_color(self):
        self.ensure_one()

        sufijo = (
            '(incluye IGV)'
            if self.precio_excedente_color_incluye_igv
            else '+ IGV'
        )

        return (
            f'{self.currency_id.symbol or "S/"} '
            f'{self.precio_excedente_color:.4f} {sufijo}'
        )

    # ==========================================================
    # CÁLCULOS POR LÍNEA
    # ==========================================================

    subtotal_bn = fields.Monetary(
        'Subtotal B/N',
        compute='_compute_subtotales',
        store=True,
        currency_field='currency_id'
    )

    subtotal_color = fields.Monetary(
        'Subtotal Color',
        compute='_compute_subtotales',
        store=True,
        currency_field='currency_id'
    )

    subtotal_linea = fields.Monetary(
        'Subtotal Línea',
        compute='_compute_subtotales',
        store=True,
        currency_field='currency_id'
    )

    currency_id = fields.Many2one(
        related='quotation_id.currency_id',
        string='Moneda',
        readonly=True
    )

    # ==========================================================
    # CAMPOS DE PRESENTACIÓN PARA PDF / COTIZACIÓN
    # ==========================================================

    tiempo_meses_cotizacion = fields.Integer(
        string='Tiempo Meses',
        compute='_compute_importes_con_igv',
        store=True,
        help=(
            'Meses usados para representar la cotización '
            'según la modalidad de pago.'
        )
    )

    precio_unitario_sin_igv = fields.Monetary(
        string='P. Unit. sin IGV',
        compute='_compute_importes_con_igv',
        store=True,
        currency_field='currency_id'
    )

    igv_unitario = fields.Monetary(
        string='IGV Unitario',
        compute='_compute_importes_con_igv',
        store=True,
        currency_field='currency_id'
    )

    precio_unitario_con_igv = fields.Monetary(
        string='P. Unit. + IGV',
        compute='_compute_importes_con_igv',
        store=True,
        currency_field='currency_id'
    )

    parcial_sin_igv_pdf = fields.Monetary(
        string='Parcial sin IGV',
        compute='_compute_importes_con_igv',
        store=True,
        currency_field='currency_id'
    )

    igv_parcial_pdf = fields.Monetary(
        string='IGV Parcial',
        compute='_compute_importes_con_igv',
        store=True,
        currency_field='currency_id'
    )

    parcial_con_igv_pdf = fields.Monetary(
        string='Parcial con IGV',
        compute='_compute_importes_con_igv',
        store=True,
        currency_field='currency_id'
    )

    @api.depends(
        'cantidad',
        'volumen_mensual_bn',
        'volumen_mensual_color',
        'precio_bn',
        'precio_color',
        'precio_bn_incluye_igv',
        'precio_color_incluye_igv',
        'quotation_id.igv',
    )
    def _compute_subtotales(self):
        for line in self:

            factor_igv = (
                1.0
                + (line.quotation_id.igv or 0.0) / 100.0
            )

            precio_bn_base = (
                line.precio_bn / factor_igv
                if line.precio_bn_incluye_igv and factor_igv
                else line.precio_bn
            )

            precio_color_base = (
                line.precio_color / factor_igv
                if line.precio_color_incluye_igv and factor_igv
                else line.precio_color
            )

            subtotal_bn = (
                line.cantidad
                * line.volumen_mensual_bn
                * precio_bn_base
            )

            subtotal_color = (
                line.cantidad
                * line.volumen_mensual_color
                * precio_color_base
            )

            line.subtotal_bn = subtotal_bn

            line.subtotal_color = subtotal_color

            line.subtotal_linea = (
                subtotal_bn + subtotal_color
            )

    @api.depends(
        'cantidad',
        'subtotal_linea',
        'quotation_id.igv',
        'quotation_id.duracion_contrato_id',
        'quotation_id.duracion_contrato_id.name',
    )
    def _compute_importes_con_igv(self):
        """
        Calcula importes para representar en PDF.

        El tiempo de meses se toma desde la duración del
        contrato, no desde la modalidad de pago.

        Ejemplo:

        P. UNIT. = 1,350.00
        CANTIDAD = 6
        TIEMPO MESES = 6
        PARCIAL = 48,600.00
        IGV = 8,748.00
        TOTAL = 57,348.00
        """
        for line in self:

            cantidad = line.cantidad or 0

            subtotal_mensual_linea = (
                line.subtotal_linea or 0.0
            )

            igv_porcentaje = (
                line.quotation_id.igv or 0.0
            )

            # Tomar meses desde la duración del contrato.
            duracion = (
                line.quotation_id.duracion_contrato_id.name
                if line.quotation_id.duracion_contrato_id
                else ''
            )

            if duracion == '6 Meses':
                tiempo_meses = 6

            elif duracion == '1 Año':
                tiempo_meses = 12

            elif duracion == '2 Años':
                tiempo_meses = 24

            else:
                tiempo_meses = 1

            if cantidad:
                precio_unitario_sin_igv = (
                    subtotal_mensual_linea / cantidad
                )

            else:
                precio_unitario_sin_igv = 0.0

            igv_unitario = (
                precio_unitario_sin_igv
                * (igv_porcentaje / 100.0)
            )

            precio_unitario_con_igv = (
                precio_unitario_sin_igv
                + igv_unitario
            )

            parcial_sin_igv = (
                precio_unitario_sin_igv
                * cantidad
                * tiempo_meses
            )

            igv_parcial = (
                parcial_sin_igv
                * (igv_porcentaje / 100.0)
            )

            parcial_con_igv = (
                parcial_sin_igv
                + igv_parcial
            )

            line.tiempo_meses_cotizacion = tiempo_meses

            line.precio_unitario_sin_igv = (
                precio_unitario_sin_igv
            )

            line.igv_unitario = igv_unitario

            line.precio_unitario_con_igv = (
                precio_unitario_con_igv
            )

            line.parcial_sin_igv_pdf = parcial_sin_igv

            line.igv_parcial_pdf = igv_parcial

            line.parcial_con_igv_pdf = parcial_con_igv

    # ==========================================================
    # OBSERVACIONES DEL EQUIPO
    # ==========================================================

    observaciones = fields.Text(
        'Observaciones del Equipo'
    )

    @api.onchange('tipo_equipo')
    def _onchange_tipo_equipo(self):
        if self.tipo_equipo == 'monocroma':
            self.volumen_mensual_color = 0

    @api.onchange('equipo_id')
    def _onchange_equipo_id(self):
        """
        Al cambiar el equipo, sugerir precios por defecto.
        """
        if self.equipo_id:
            # Lógica futura para precios sugeridos por modelo.
            pass


# ==============================================================
# MODALIDADES DE PAGO
# ==============================================================

class CopierPaymentMode(models.Model):
    """
    Modalidades de pago disponibles.
    """
    _name = 'copier.payment.mode'
    _description = 'Modalidades de Pago para Alquiler'
    _order = 'frecuencia_meses'

    name = fields.Char(
        'Nombre',
        required=True
    )

    descripcion = fields.Text(
        'Descripción'
    )

    frecuencia_meses = fields.Integer(
        'Frecuencia en Meses',
        required=True,
        help='Cada cuántos meses se realizará el pago'
    )

    descuento_porcentaje = fields.Float(
        'Descuento (%)',
        default=0.0,
        help='Descuento adicional por elegir esta modalidad'
    )

    activo = fields.Boolean(
        'Activo',
        default=True
    )

    # ==========================================================
    # RESTRICCIONES SQL
    # ==========================================================

    _frecuencia_positiva = models.Constraint(
        'CHECK(frecuencia_meses > 0)',
        'La frecuencia debe ser mayor a 0'
    )

    _descuento_valido = models.Constraint(
        'CHECK(descuento_porcentaje >= 0 '
        'AND descuento_porcentaje <= 100)',
        'El descuento debe estar entre 0% y 100%'
    )

    @api.model
    def _create_default_payment_modes(self):
        """
        Crea las modalidades de pago por defecto
        si no existen.
        """
        modes = [
            {
                'name': 'Pago Mensual',
                'descripcion': 'Pago mensual estándar',
                'frecuencia_meses': 1,
                'descuento_porcentaje': 0.0,
            },
            {
                'name': 'Pago Trimestral',
                'descripcion': (
                    'Pago cada 3 meses con descuento'
                ),
                'frecuencia_meses': 3,
                'descuento_porcentaje': 5.0,
            },
            {
                'name': 'Pago Semestral',
                'descripcion': (
                    'Pago cada 6 meses con descuento'
                ),
                'frecuencia_meses': 6,
                'descuento_porcentaje': 8.0,
            },
            {
                'name': 'Pago Anual',
                'descripcion': (
                    'Pago anual anticipado con máximo descuento'
                ),
                'frecuencia_meses': 12,
                'descuento_porcentaje': 15.0,
            },
        ]

        for mode_data in modes:
            if not self.search([
                ('name', '=', mode_data['name']),
            ], limit=1):
                self.create(mode_data)


# ==============================================================
# EXTENSIÓN DEL MODELO COPIER.COMPANY
# ==============================================================

class CopierCompany(models.Model):
    _inherit = 'copier.company'

    cotizacion_origen_id = fields.Many2one(
        'copier.quotation',
        string='Cotización Origen',
        readonly=True,
        help=(
            'Cotización desde la cual se generó este contrato'
        )
    )

    observaciones_contrato = fields.Text(
        'Observaciones del Contrato'
    )