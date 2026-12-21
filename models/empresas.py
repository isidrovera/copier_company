# -*- coding: utf-8 -*-

from odoo import models, fields


class ResPartner(models.Model):
    _inherit = 'res.partner'

    # Permisos de acceso al portal
    has_license = fields.Boolean(
        string='Tiene licencia',
        default=False,
    )

    allow_downloads = fields.Boolean(
        string='Permitir Descargas',
        default=False,
        help='Indica si este contacto tiene permiso para realizar descargas',
    )

    portal_empresa_ids = fields.Many2many(
        'res.partner',
        'res_partner_portal_empresa_rel',
        'contacto_id',
        'empresa_id',
        string='Empresas visibles en portal',
        domain=[('is_company', '=', True)],
        help='Empresas adicionales cuyos equipos podrá ver este contacto en el portal.',
    )

    # Información de registro y correo
    mail_cc = fields.Char(
        string='CC de correo',
        help='Dirección de correo para CC en notificaciones',
    )

    registration_ip = fields.Char(
        string='IP de registro',
        readonly=True,
    )

    registration_date = fields.Datetime(
        string='Fecha de registro',
        readonly=True,
    )

    is_verified_email = fields.Boolean(
        string='Email verificado',
        default=False,
    )

    # Distribuidores
    is_distributor = fields.Boolean(
        string='Es Distribuidor',
        default=False,
        help='Marcar si este contacto es un distribuidor de máquinas',
    )

    # Notificaciones WhatsApp
    whatsapp_phone = fields.Char(
        string='Teléfono WhatsApp',
        help='Número de teléfono para notificaciones por WhatsApp',
    )

    notify_new_stock = fields.Boolean(
        string='Notificar Nuevo Stock',
        default=True,
        help='Recibir notificaciones cuando lleguen nuevas máquinas',
    )

    notify_orders = fields.Boolean(
        string='Notificar Órdenes',
        default=True,
        help='Recibir notificaciones sobre el estado de las órdenes',
    )

    # Preferencias de máquinas
    # preferred_brands se mantiene sin declarar hasta que exista su modelo.
    preferred_types = fields.Selection(
        [
            ('monocroma', 'Monocroma'),
            ('color', 'Color'),
            ('both', 'Ambas'),
        ],
        string='Tipos Preferidos',
        default='both',
        help='Tipos de máquinas de interés',
    )

    # Contadores de órdenes y máquinas
    copier_order_count = fields.Integer(
        string='Órdenes de Máquinas',
        compute='_compute_copier_order_count',
    )

    copier_machine_count = fields.Integer(
        string='Máquinas Compradas',
        compute='_compute_copier_machine_count',
    )

    def _compute_copier_order_count(self):
        """Contar órdenes que contienen máquinas usadas."""
        for partner in self:
            if 'sale_order_ids' in partner._fields:
                orders = partner.sale_order_ids.filtered(
                    lambda o: any(
                        line.product_id.name == 'Venta de Máquina Usada'
                        for line in o.order_line
                    )
                )
                partner.copier_order_count = len(orders)
            else:
                partner.copier_order_count = 0

    def _compute_copier_machine_count(self):
        """Contar máquinas compradas por este distribuidor."""
        for partner in self:
            if 'copier.stock' not in self.env:
                partner.copier_machine_count = 0
                continue

            try:
                partner.copier_machine_count = self.env['copier.stock'].search_count([
                    ('reserved_by', '=', partner.id),
                    ('state', '=', 'sold'),
                ])
            except Exception:
                partner.copier_machine_count = 0

    def action_view_copier_orders(self):
        """Ver órdenes de máquinas de este distribuidor."""
        self.ensure_one()

        if 'sale_order_ids' not in self._fields:
            return False

        orders = self.sale_order_ids.filtered(
            lambda o: any(
                line.product_id.name == 'Venta de Máquina Usada'
                for line in o.order_line
            )
        )

        return {
            'name': f'Órdenes de {self.name}',
            'type': 'ir.actions.act_window',
            'res_model': 'sale.order',
            'view_mode': 'list,form',
            'domain': [('id', 'in', orders.ids)],
            'context': {'default_partner_id': self.id},
        }

    def action_view_copier_machines(self):
        """Ver máquinas compradas por este distribuidor."""
        self.ensure_one()

        if 'copier.stock' not in self.env:
            return False

        return {
            'name': f'Máquinas de {self.name}',
            'type': 'ir.actions.act_window',
            'res_model': 'copier.stock',
            'view_mode': 'list,form',
            'domain': [
                ('reserved_by', '=', self.id),
                ('state', '=', 'sold'),
            ],
        }
