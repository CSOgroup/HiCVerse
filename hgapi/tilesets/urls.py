from django.conf.urls import url, include
from tilesets import views
from rest_framework.routers import SimpleRouter

router = SimpleRouter()
router.register(r'tilesets', views.TilesetsViewSet, 'tilesets')

urlpatterns = [
    url(r'^viewconf', views.viewconfs),
    url(r'^uids_by_filename', views.uids_by_filename),
    url(r'^tiles/$', views.tiles),
    url(r'^tileset_info/$', views.tileset_info),
    url(r'^suggest/$', views.suggest),
    url(r'^', include(router.urls)),
    url(r'^link_tile/$', views.link_tile),
    url(r'^register_url/$', views.register_url),
    url(r'^api-auth/', include('rest_framework.urls', namespace='rest_framework')),
    url(r'^chrom-sizes/$', views.sizes),
    url(r'^available-chrom-sizes/$', views.available_chrom_sizes),
]
