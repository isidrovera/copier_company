# -*- coding: utf-8 -*-
# Archivo: copier_company/controllers/purchase_api.py

import base64
import binascii
import json
import logging
import uuid

from datetime import datetime
from html import escape

from odoo import http
from odoo.exceptions import UserError, ValidationError
from odoo.http import request
from odoo.tools.binary import BinaryBytes


_logger = logging.getLogger(__name__)

NOTIFICATION_EMAIL = 'isidro@copiercompanysac.com'


class PurchaseApiController(http.Controller):

    # =========================================================================
    # ENDPOINT PRINCIPAL
    # =========================================================================

    @http.route(
        '/copier/crear_compra',
        type='jsonrpc',
        auth='bearer',
        bearer_scope='rpc',
        methods=['POST'],
        csrf=False,
    )
    def crear_compra(self, **kwargs):

        _logger.info('[crear_compra] Inicio de solicitud')

        # La API utiliza sudo() para completar el flujo de compras.
        # Solo se permite a administradores autorizados.
        user = request.env.user

        if not (
            user.has_group('purchase.group_purchase_manager')
            or user.has_group('base.group_system')
        ):
            return {
                'success': False,
                'error': 'Usuario no autorizado para crear compras.',
            }

        try:

            # Odoo entrega los parámetros JSON-RPC mediante kwargs.
            data = kwargs

            # Compatibilidad con solicitudes que incluyan params.
            if isinstance(data.get('params'), dict):
                data = data['params']

            if not isinstance(data, dict):
                return {
                    'success': False,
                    'error': 'Formato de solicitud no válido.',
                }

            # Evitar guardar operaciones incompletas
            # cuando se produce una excepción.
            with request.env.cr.savepoint():
                return self._procesar_compra(data)

        except (UserError, ValidationError) as e:

            _logger.warning(
                '[crear_compra] Validación fallida: %s',
                str(e),
            )

            return {
                'success': False,
                'error': str(e),
            }

        except Exception:

            _logger.exception(
                '[crear_compra] Error al procesar la compra'
            )

            return {
                'success': False,
                'error': (
                    'Error al procesar la compra. '
                    'Revise el registro del servidor.'
                ),
            }

    # =========================================================================
    # PROCESAMIENTO PRINCIPAL
    # =========================================================================

    def _procesar_compra(self, data):

        invoice_id = str(
            data.get('invoice_id') or ''
        ).strip()

        supplier_ruc = str(
            data.get('supplier_ruc') or ''
        ).strip()

        currency_name = str(
            data.get('currency') or 'USD'
        ).strip().upper()

        if not invoice_id:
            raise UserError(
                'Debe indicar el número de factura.'
            )

        if not supplier_ruc:
            raise UserError(
                'Debe indicar el RUC del proveedor.'
            )

        data = dict(data)

        data.update({
            'invoice_id': invoice_id,
            'supplier_ruc': supplier_ruc,
            'currency': currency_name,
        })

        _logger.info(
            '[crear_compra] Factura: %s | RUC: %s | Moneda: %s',
            invoice_id,
            supplier_ruc,
            currency_name,
        )

        # ---------------------------------------------------------------------
        # NORMALIZAR LÍNEAS
        # ---------------------------------------------------------------------

        lines_data = data.get('lines') or []

        # Compatibilidad con el formato anterior.
        if not lines_data and data.get('description'):

            lines_data = [{
                'description': data.get('description', ''),
                'quantity': data.get('quantity', 1),
                'unit_price': data.get('unit_price', 0),
                'unit_price_with_igv': data.get(
                    'unit_price_with_igv', 0
                ),
                'line_amount': data.get('line_amount', 0),
                'tax_amount': data.get('tax_amount', 0),
            }]

        if not isinstance(lines_data, list):
            raise UserError(
                'Las líneas de factura deben enviarse como una lista.'
            )

        if not lines_data:
            return {
                'success': False,
                'error': 'Payload sin líneas de factura.',
            }

        for line in lines_data:

            if not isinstance(line, dict):
                raise UserError(
                    'Una línea de factura tiene un formato no válido.'
                )

        _logger.info(
            '[crear_compra] Total líneas: %s',
            len(lines_data),
        )

        # ---------------------------------------------------------------------
        # IDEMPOTENCIA 1: ORDEN DE COMPRA EXISTENTE
        # ---------------------------------------------------------------------

        existing_po = request.env[
            'purchase.order'
        ].sudo().search([
            ('partner_ref', '=', invoice_id),
            ('company_id', '=', request.env.company.id),
        ], limit=1)

        if existing_po:

            _logger.info(
                '[crear_compra] Factura %s procesada previamente: %s',
                invoice_id,
                existing_po.name,
            )

            return {
                'success': True,
                'duplicate': True,
                'po_id': existing_po.id,
                'po_name': existing_po.name,
                'po_url': '/odoo/purchase/%d' % existing_po.id,
                'message': 'La factura ya fue procesada previamente.',
            }

        # ---------------------------------------------------------------------
        # IDEMPOTENCIA 2: PRODUCTOS PENDIENTES
        # ---------------------------------------------------------------------

        existing_pending = request.env[
            'purchase.product.pending'
        ].sudo().search([
            ('invoice_id', '=', invoice_id),
            ('supplier_ruc', '=', supplier_ruc),
            ('state', '=', 'pending'),
        ])

        if existing_pending:

            group_token = existing_pending[0].group_token

            resolver_url = self._get_resolver_url(
                group_token
            )

            return {
                'success': False,
                'pending': True,
                'duplicate_pending': True,
                'group_token': group_token,
                'resolver_url': resolver_url,
                'pending_count': len(existing_pending),
                'message': (
                    'La factura ya tiene productos '
                    'pendientes de resolución.'
                ),
            }

        # ---------------------------------------------------------------------
        # 1. PROVEEDOR
        # ---------------------------------------------------------------------

        partner = self._buscar_o_crear_proveedor(data)

        # ---------------------------------------------------------------------
        # 2. MONEDA
        # ---------------------------------------------------------------------

        currency = self._buscar_moneda(currency_name)

        if not currency:
            raise UserError(
                'No se encontró la moneda %s.' % currency_name
            )

        currency_id = currency.id

        # ---------------------------------------------------------------------
        # 3. RESOLVER PRODUCTOS
        # ---------------------------------------------------------------------

        resolved_lines = []
        unknown_lines = []

        for idx, line in enumerate(lines_data):

            line_desc = (
                line.get('description') or ''
            ).strip()

            product = self._buscar_producto(line_desc)

            if product:

                resolved_lines.append({
                    'product': product,
                    'line_data': line,
                })

            else:

                _logger.info(
                    '[crear_compra] Producto pendiente: %s',
                    line_desc[:100],
                )

                unknown_lines.append({
                    'line_data': line,
                    'index': idx,
                })

        _logger.info(
            '[crear_compra] Resueltas: %s | Desconocidas: %s',
            len(resolved_lines),
            len(unknown_lines),
        )

        # ---------------------------------------------------------------------
        # 4. PRODUCTOS DESCONOCIDOS
        # ---------------------------------------------------------------------

        if unknown_lines:

            group_token = str(uuid.uuid4())

            pendings = []

            for item in unknown_lines:

                pending = self._crear_pendiente(
                    data,
                    item['line_data'],
                    item['index'],
                    group_token,
                )

                pendings.append(pending)

            self._enviar_notificacion_grupo(
                data,
                pendings,
                resolved_lines,
                group_token,
            )

            resolver_url = self._get_resolver_url(
                group_token
            )

            return {
                'success': False,
                'pending': True,
                'group_token': group_token,
                'resolver_url': resolver_url,
                'pending_count': len(pendings),
                'resolved_count': len(resolved_lines),
                'unknown_count': len(unknown_lines),
                'invoice_id': invoice_id,
                'message': (
                    '%s producto(s) desconocido(s). '
                    'PO no se creó hasta resolver todos.'
                ) % len(pendings),
            }

        # ---------------------------------------------------------------------
        # 5. CREAR ORDEN DE COMPRA
        # ---------------------------------------------------------------------

        issue_date = self._parse_date(
            data.get('issue_date')
        )

        due_date = self._parse_date(
            data.get('due_date'),
            default=issue_date,
        )

        tax_ids = self._buscar_tax_ids()

        result = self._crear_y_confirmar_po(
            data,
            partner,
            currency_id,
            resolved_lines,
            tax_ids,
            issue_date,
            due_date,
        )

        _logger.info(
            '[crear_compra] Compra procesada: %s',
            result.get('po_name'),
        )

        return result

    # =========================================================================
    # HELPERS
    # =========================================================================

    def _get_resolver_url(self, group_token):
        """
        Obtiene la URL de resolución de productos.

        Odoo 20 utiliza get_str() en lugar de get_param().
        """

        base_url = (
            request.env[
                'ir.config_parameter'
            ].sudo().get_str(
                'web.base.url',
                '',
            ) or ''
        ).rstrip('/')

        return '%s/copier/resolver-producto/%s' % (
            base_url,
            group_token,
        )

    def _buscar_o_crear_proveedor(self, data):

        ruc = data.get('supplier_ruc', '')

        Partner = request.env[
            'res.partner'
        ].sudo()

        partner = Partner.search([
            ('vat', '=', ruc),
        ], limit=1)

        if not partner:

            partner = Partner.create({
                'name': data.get(
                    'supplier_name',
                    'Proveedor sin nombre',
                ),
                'vat': ruc,
                'supplier_rank': 1,
                'country_id': request.env.ref('base.pe').id,
            })

            _logger.info(
                '[crear_compra] Proveedor creado: %s (ID: %s)',
                partner.name,
                partner.id,
            )

        return partner

    def _buscar_moneda(self, currency_name):

        return request.env[
            'res.currency'
        ].sudo().search([
            ('name', '=', currency_name),
        ], limit=1)

    def _buscar_producto(self, description):

        if not description:
            return False

        Product = request.env[
            'product.product'
        ].sudo()

        # Búsqueda por nombre exacto.
        product = Product.search([
            ('name', '=', description),
        ], limit=1)

        if product:
            return product

        # Búsqueda por alias.
        desc_lower = description.lower()

        alias = request.env[
            'product.name.alias'
        ].sudo().search([
            ('name', '=', desc_lower),
        ], limit=1)

        if alias:

            product = Product.search([
                ('product_tmpl_id', '=', alias.product_id.id),
            ], limit=1)

            if product:
                return product

        return False

    def _buscar_tax_ids(self):

        Tax = request.env[
            'account.tax'
        ].sudo()

        igv = Tax.search([
            ('amount', '=', 18),
            ('type_tax_use', '=', 'purchase'),
            ('active', '=', True),
            ('company_id', '=', request.env.company.id),
        ], limit=1)

        if not igv:
            raise UserError(
                'No se encontró el impuesto IGV de compras al 18% '
                'para la compañía actual.'
            )

        return [(4, igv.id)]

    def _parse_date(self, date_str, default=None):

        if not date_str:
            return default or datetime.now()

        try:

            return datetime.strptime(
                date_str.strip(),
                '%Y-%m-%d',
            )

        except (ValueError, AttributeError):

            return default or datetime.now()

    # =========================================================================
    # ORDEN DE COMPRA
    # =========================================================================

    def _crear_y_confirmar_po(
        self,
        data,
        partner,
        currency_id,
        resolved_lines,
        tax_ids,
        date_order,
        date_planned,
    ):

        """
        Crea la orden de compra con todas las líneas resueltas,
        la confirma y procesa la recepción correspondiente.
        """

        order_lines_vals = []

        for item in resolved_lines:

            product = item['product']
            line = item['line_data']

            try:

                qty = float(
                    line.get('quantity', 1)
                )

                price = float(
                    line.get('unit_price', 0)
                )

            except (TypeError, ValueError):

                raise UserError(
                    'Cantidad o precio no válido en el producto %s.'
                    % product.display_name
                )

            desc = line.get('description', '')

            order_lines_vals.append((0, 0, {
                'product_id': product.id,
                'name': desc,
                'product_qty': qty,
                'price_unit': price,
                'tax_ids': tax_ids,
                'date_planned': date_planned,
            }))

        PO = request.env[
            'purchase.order'
        ].sudo()

        po = PO.create({
            'partner_id': partner.id,
            'company_id': request.env.company.id,
            'currency_id': currency_id,
            'date_order': date_order,
            'date_planned': date_planned,
            'partner_ref': data.get('invoice_id', ''),
            'note': 'Factura: %s | Vencimiento: %s' % (
                data.get('invoice_id', ''),
                data.get('due_date', ''),
            ),
            'order_line': order_lines_vals,
        })

        _logger.info(
            '[crear_compra] Orden creada: %s (ID: %s)',
            po.name,
            po.id,
        )

        # Confirmar orden de compra.
        po.button_confirm()

        _logger.info(
            '[crear_compra] Orden confirmada: %s | Estado: %s',
            po.name,
            po.state,
        )

        # Adjuntar PDF y XML.
        self._adjuntar_archivos(po, data)

        # Procesar recepción.
        reception_state = self._validar_recepciones(
            po,
            resolved_lines,
        )

        return {
            'success': True,
            'po_id': po.id,
            'po_name': po.name,
            'po_state': po.state,
            'po_url': '/odoo/purchase/%d' % po.id,
            'partner_id': partner.id,
            'partner_name': partner.name,
            'invoice_id': data.get('invoice_id'),
            'lines_count': len(resolved_lines),
            'reception_state': reception_state,
        }

    # =========================================================================
    # ARCHIVOS ADJUNTOS - ODOO 20
    # =========================================================================

    def _adjuntar_archivos(self, po, data):

        Attachment = request.env[
            'ir.attachment'
        ].sudo()

        invoice_id = data.get(
            'invoice_id',
            'factura',
        )

        archivos = [
            (
                'pdf_base64',
                'pdf',
                'application/pdf',
            ),
            (
                'xml_base64',
                'xml',
                'application/xml',
            ),
        ]

        for key, extension, mimetype in archivos:

            contenido_base64 = data.get(key)

            if not contenido_base64:
                continue

            try:

                contenido = base64.b64decode(
                    contenido_base64,
                    validate=True,
                )

            except (ValueError, TypeError, binascii.Error):

                raise UserError(
                    'El archivo %s no contiene Base64 válido.'
                    % extension.upper()
                )

            if not contenido:
                continue

            # Odoo 20:
            # ir.attachment utiliza raw y BinaryBytes.
            attachment = Attachment.create({
                'name': '%s.%s' % (
                    invoice_id,
                    extension,
                ),
                'type': 'binary',
                'raw': BinaryBytes(contenido),
                'res_model': 'purchase.order',
                'res_id': po.id,
                'mimetype': mimetype,
            })

            _logger.info(
                '[crear_compra] Archivo %s adjuntado (ID: %s)',
                extension.upper(),
                attachment.id,
            )

    # =========================================================================
    # RECEPCIÓN DE PRODUCTOS
    # =========================================================================

    def _validar_recepciones(
        self,
        po,
        resolved_lines,
    ):

        """
        Valida automáticamente la recepción de productos
        sin seguimiento por lote o número de serie.

        Si hay productos con seguimiento, conserva la
        recepción pendiente para su procesamiento manual.
        """

        pickings = po.picking_ids.filtered(
            lambda p: p.state not in ('done', 'cancel')
        )

        if not pickings:
            return 'no_picking'

        picking = pickings[0]

        moves = picking.move_ids.filtered(
            lambda m: m.state not in ('done', 'cancel')
        )

        # Comprobar si hay productos con seguimiento.
        has_tracked = any(
            move.product_id.product_tmpl_id.tracking != 'none'
            for move in moves
        )

        if has_tracked:

            _logger.info(
                '[crear_compra] Recepción %s pendiente de series o lotes',
                picking.name,
            )

            return 'pending_serial'

        # Cada movimiento recibe únicamente su cantidad
        # demandada, evitando duplicar cantidades cuando
        # el mismo producto aparece en varias líneas.
        for move in moves:

            move.quantity = move.product_uom_qty

            _logger.info(
                '[crear_compra] Movimiento %s | Cantidad: %s',
                move.id,
                move.quantity,
            )

        picking.with_context(
            skip_backorder=True,
            skip_immediate=True,
        ).button_validate()

        _logger.info(
            '[crear_compra] Recepción %s | Estado: %s',
            picking.name,
            picking.state,
        )

        if picking.state == 'done':
            return 'done'

        return picking.state

    # =========================================================================
    # PRODUCTOS PENDIENTES
    # =========================================================================

    def _crear_pendiente(
        self,
        data,
        line,
        line_index,
        group_token,
    ):

        """
        Crea un registro pendiente por cada línea de factura
        cuyo producto todavía no se encuentra registrado.
        """

        pending = request.env[
            'purchase.product.pending'
        ].sudo().create({

            'group_token': group_token,

            'description_proveedor': line.get(
                'description',
                '',
            ),

            'line_index': line_index,

            'line_quantity': float(
                line.get('quantity', 0) or 0
            ),

            'line_unit_price': float(
                line.get('unit_price', 0) or 0
            ),

            'supplier_name': data.get(
                'supplier_name',
                '',
            ),

            'supplier_ruc': data.get(
                'supplier_ruc',
                '',
            ),

            'invoice_id': data.get(
                'invoice_id',
                '',
            ),

            'currency_name': data.get(
                'currency',
                'USD',
            ),

            'invoice_payload': json.dumps(data),

            'state': 'pending',
        })

        _logger.info(
            '[crear_compra] Pendiente creado: ID=%s | Línea=%s',
            pending.id,
            line_index,
        )

        return pending

    # =========================================================================
    # NOTIFICACIÓN POR CORREO
    # =========================================================================

    def _enviar_notificacion_grupo(
        self,
        data,
        pendings,
        resolved_lines,
        group_token,
    ):

        """
        Envía una única notificación con todos los productos
        desconocidos de la factura.
        """

        resolver_url = self._get_resolver_url(
            group_token
        )

        # Escapar textos provenientes de la factura
        # antes de incorporarlos al contenido HTML.
        invoice_id = escape(
            str(data.get('invoice_id') or '')
        )

        supplier_name = escape(
            str(data.get('supplier_name') or '')
        )

        supplier_ruc = escape(
            str(data.get('supplier_ruc') or '')
        )

        issue_date = escape(
            str(data.get('issue_date') or '')
        )

        currency = escape(
            str(data.get('currency') or 'USD')
        )

        safe_url = escape(
            resolver_url,
            quote=True,
        )

        # ---------------------------------------------------------------------
        # PRODUCTOS DESCONOCIDOS
        # ---------------------------------------------------------------------

        unknown_rows = ''

        for pending in pendings:

            description = escape(
                str(pending.description_proveedor or '')
            )

            quantity = escape(
                str(pending.line_quantity)
            )

            price = escape(
                str(pending.line_unit_price)
            )

            unknown_rows += f'''
                <tr>
                    <td style="padding:10px;
                               border-bottom:1px solid #eee;">

                        <strong style="color:#c0392b;">
                            {description}
                        </strong>

                        <br/>

                        <span style="color:#666;
                                     font-size:13px;">
                            Cantidad: {quantity}
                            &nbsp;|&nbsp;
                            Precio: {price} {currency}
                        </span>

                    </td>
                </tr>
            '''

        # ---------------------------------------------------------------------
        # PRODUCTOS RESUELTOS
        # ---------------------------------------------------------------------

        resolved_rows = ''

        for item in resolved_lines:

            product_name = escape(
                str(item['product'].name or '')
            )

            quantity = escape(
                str(
                    item['line_data'].get(
                        'quantity',
                        '',
                    )
                )
            )

            resolved_rows += f'''
                <tr>
                    <td style="padding:8px;
                               border-bottom:1px solid #eee;
                               color:#27ae60;">

                        ✓ {product_name}

                        <span style="color:#666;">
                            (qty: {quantity})
                        </span>

                    </td>
                </tr>
            '''

        resolved_section = ''

        if resolved_rows:

            resolved_section = f'''
                <h4 style="color:#27ae60;
                           margin-top:24px;">
                    Ya resueltos automáticamente:
                </h4>

                <table style="border-collapse:collapse;
                              width:100%;
                              background:#f0f9f0;
                              border:1px solid #c3e6c3;
                              border-radius:4px;">

                    {resolved_rows}

                </table>
            '''

        # ---------------------------------------------------------------------
        # CUERPO DEL CORREO
        # ---------------------------------------------------------------------

        subject = (
            'Productos desconocidos en factura %s — Acción requerida'
            % data.get('invoice_id', '')
        )

        body = f'''
            <div style="font-family:Arial,sans-serif;
                        max-width:600px;">

                <p>Hola Isidro,</p>

                <p>
                    La factura <strong>{invoice_id}</strong>
                    de <strong>{supplier_name}</strong> tiene
                    <strong style="color:#c0392b;">
                        {len(pendings)} producto(s) desconocido(s)
                    </strong>
                    que necesitan resolución antes de crear
                    la orden de compra.
                </p>

                <h3 style="color:#c0392b;
                           margin-top:24px;">
                    Productos a resolver:
                </h3>

                <table style="border-collapse:collapse;
                              width:100%;
                              background:#fff8f8;
                              border:1px solid #f5c6cb;
                              border-radius:4px;">

                    {unknown_rows}

                </table>

                {resolved_section}

                <p style="margin-top:24px;">

                    <a href="{safe_url}"
                       style="background:#875A7B;
                              color:white;
                              padding:14px 28px;
                              text-decoration:none;
                              border-radius:4px;
                              display:inline-block;
                              font-weight:bold;">

                        Resolver todos los productos

                    </a>

                </p>

                <p style="color:#666;
                          font-size:12px;
                          margin-top:16px;">

                    O copia este enlace: {safe_url}

                </p>

                <hr style="margin-top:24px;
                           border:none;
                           border-top:1px solid #eee;"/>

                <p style="color:#999;
                          font-size:11px;">

                    Factura: {invoice_id}
                    &middot;
                    RUC: {supplier_ruc}
                    &middot;
                    Fecha emisión: {issue_date}

                </p>

            </div>
        '''

        mail = request.env[
            'mail.mail'
        ].sudo().create({
            'subject': subject,
            'body_html': body,
            'email_to': NOTIFICATION_EMAIL,
            'auto_delete': True,
        })

        mail.send()

        _logger.info(
            '[crear_compra] Notificación enviada | Pendientes: %s',
            len(pendings),
        )