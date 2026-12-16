# apps/core/school_context.py  (FULL REPLACEMENT — Phase 2)
#
# Makes the visitor's school available in every template:
#
#   {{ current_school }}            the SchoolProfile (name, logo, motto, …)
#   {{ school_names.printout }}     "College of Health, Yamfo" / the school's name
#   {{ school_names.formal }}       "Yamfo College of Health" / the school's name
#   {{ school_names.short }}        "COHY" / the short code
#   {{ school_names.name }}         the name as stored

from apps.core.school import school_names


def current_school(request):
    school = getattr(request, 'school', None)
    return {
        'current_school': school,
        'school_names': school_names(school),
    }