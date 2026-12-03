.. _using-datedataparser:


Using DateDataParser
--------------------

:func:`dateparser.parse` uses a default parser which tries to detect language
every time it is called and is not the most efficient way while parsing dates
from the same source.

:class:`DateDataParser <dateparser.date.DateDataParser>` provides an alternate and efficient way
to control language detection behavior.

See :ref:`performance` for ways to make parsing faster.

:class:`dateparser.date.DateDataParser` can also be initialized with known languages:

    >>> ddp = DateDataParser(languages=['de', 'nl'])
    >>> ddp.get_date_data('vr jan 24, 2014 12:49')
    DateData(date_obj=datetime.datetime(2014, 1, 24, 12, 49), period='day', locale='nl', parts=('year', 'month', 'day', 'time'))
    >>> ddp.get_date_data('18.10.14 um 22:56 Uhr')
    DateData(date_obj=datetime.datetime(2014, 10, 18, 22, 56), period='day', locale='de', parts=('year', 'month', 'day', 'time'))
    >>> ddp.get_date_data('11 July 2012')
    DateData(date_obj=None, period='day', locale=None, parts=())

For relative dates, :attr:`~dateparser.date.DateData.relative_delta` holds the
parsed offset:

    >>> ddp.get_date_data('vor 3 Jahren und 6 Monaten').relative_delta
    RelativeDelta(years=-3, months=-6)

.. autoclass:: dateparser.RelativeDelta

Parsing dates written in the same order
---------------------------------------

To parse dates that share a date order, such as those of a CSV column, use
:func:`dateparser.parse_many`, which finds the date order that fits all of
them:

    >>> from dateparser import parse_many
    >>> list(parse_many(['2015/2/3', '2015/31/12']))
    [datetime.datetime(2015, 3, 2, 0, 0), datetime.datetime(2015, 12, 31, 0, 0)]
