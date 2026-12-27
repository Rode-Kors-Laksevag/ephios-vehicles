from ephios.core.plugins import PluginSignal

maintenance_due = PluginSignal()
"""
This signal is sent out to ask when the maintenance kept outside the bookings is next due.
Receivers will receive ``vehicles`` and should return the day of each vehicle that has one, by
the vehicle's pk.
"""
