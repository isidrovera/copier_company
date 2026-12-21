# -*- coding: utf-8 -*-

from odoo import http
from odoo.http import request

import werkzeug


class ManualController(http.Controller):

    @http.route(
        ['/manuales', '/manuales/buscar'],
        type='http',
        auth='public',
        website=True,
    )
    def list_manuals(self, q=None, sort_by='name', **kw):

        domain = [
            ('active', '=', True),
        ]

        # Buscar por texto si se proporciona
        if q:
            domain.extend([
                '|',
                ('name', 'ilike', q),
                ('description', 'ilike', q),
            ])

        # Ordenar resultados
        order = 'name ASC'

        if sort_by == 'date':
            order = 'create_date DESC'

        categories = request.env[
            'secure_pdf_viewer.category'
        ].sudo().search([])

        manuals = request.env[
            'secure_pdf_viewer.manual'
        ].sudo().search(
            domain,
            order=order,
        )

        values = {
            'categories': categories,
            'manuals': manuals,
            'category': None,
            'category_id': None,
            'search_query': q,
            'sort_by': sort_by,
        }

        return request.render(
            'copier_company.manuals_list',
            values,
        )

    @http.route(
        '/manuales/categoria/<int:category_id>',
        type='http',
        auth='public',
        website=True,
    )
    def list_manuals_by_category(
        self,
        category_id,
        sort_by='name',
        **kw,
    ):

        category = request.env[
            'secure_pdf_viewer.category'
        ].sudo().browse(category_id)

        if not category.exists():
            return werkzeug.utils.redirect('/manuales')

        # Ordenar resultados
        order = 'name ASC'

        if sort_by == 'date':
            order = 'create_date DESC'

        categories = request.env[
            'secure_pdf_viewer.category'
        ].sudo().search([])

        manuals = request.env[
            'secure_pdf_viewer.manual'
        ].sudo().search([
            ('category_id', '=', category_id),
            ('active', '=', True),
        ], order=order)

        values = {
            'categories': categories,
            'manuals': manuals,
            'category': category,
            'category_id': int(category_id),
            'search_query': None,
            'sort_by': sort_by,
        }

        return request.render(
            'copier_company.manuals_list',
            values,
        )

    @http.route(
        '/manuales/ver/<int:manual_id>',
        type='http',
        auth='public',
        website=True,
    )
    def view_manual(self, manual_id):

        manual = request.env[
            'secure_pdf_viewer.manual'
        ].sudo().browse(manual_id)

        if not manual.exists() or not manual.active:
            return werkzeug.utils.redirect('/manuales')

        # Incrementar contador de accesos
        if hasattr(manual, 'increment_access_count'):
            manual.increment_access_count()

        values = {
            'manual': manual,
        }

        return request.render(
            'copier_company.manual_viewer',
            values,
        )

    @http.route(
        '/manuales/pdf/<int:manual_id>',
        type='http',
        auth='public',
        website=True,
    )
    def get_pdf_content(self, manual_id):
        """
        Proporciona el contenido PDF para su visualización
        dentro del navegador.

        Compatible con los campos BinaryValue de Odoo 20.
        """

        manual = request.env[
            'secure_pdf_viewer.manual'
        ].sudo().browse(manual_id)

        if not manual.exists() or not manual.active:
            return werkzeug.utils.redirect('/manuales')

        # Verificar que exista un archivo PDF
        if not manual.pdf_file:
            return request.not_found()

        # Odoo 20: los campos binarios devuelven BinaryValue.
        # El contenido se obtiene directamente, sin Base64.
        pdf_content = bytes(manual.pdf_file.content)

        if not pdf_content:
            return request.not_found()

        # Encabezados para visualización dentro del navegador,
        # evitando almacenamiento en caché.
        headers = [
            ('Content-Type', 'application/pdf'),
            ('Content-Length', str(len(pdf_content))),
            ('Content-Disposition', 'inline'),
            ('X-Content-Type-Options', 'nosniff'),
            (
                'Cache-Control',
                'no-store, no-cache, must-revalidate, max-age=0',
            ),
            ('Pragma', 'no-cache'),
            ('Expires', '0'),
        ]

        return request.make_response(
            pdf_content,
            headers=headers,
        )