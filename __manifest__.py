{'name': 'Equipment Desk',
 'summary': 'Request, approve, hand over and recover serialized IT equipment',
 'description': 'Equipment requests with line-manager approvals, serialized '
                'internal stock transfers, receipt confirmation, returns, PDF '
                'handover records and an idempotent onboarding API.',
 'version': '19.0.0.2.0',
 'category': 'Human Resources',
 'license': 'LGPL-3',
 'author': 'Equipment Desk',
 'depends': ['hr', 'stock', 'mail'],
 'data': ['security/equipment_security.xml',
          'security/ir.model.access.csv',
          'data/equipment_data.xml'],
 'application': True,
 'installable': True}
