from patera.admin import AdminInterface


class Admin(AdminInterface):
    """
    Patera Admin at /admin. Configured by ``Config.ADMIN``; its sign-in and
    sign-out use the application's JWT endpoints. Users with the ADMIN role
    receive every Admin permission (see AccountService.roles_of).

    Admin shows the exams database (``@admin_database`` on ``ExamsDb``) and
    every model of it, because the models' shared ``Base.Meta`` sets
    ``expose_in_admin``.
    """
