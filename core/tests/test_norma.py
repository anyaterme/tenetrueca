from django.test import TestCase
from django.urls import reverse


class NormaPageTests(TestCase):
    def test_anonymous_visitor_sees_the_provisional_text_in_the_public_layout(self):
        self.assertEqual(reverse('norma'), '/norma/')
        response = self.client.get('/norma/')

        self.assertEqual(response.status_code, 200)
        self.assertTemplateUsed(response, 'layouts/public.html')
        self.assertTemplateUsed(response, 'components/header.html')
        self.assertTemplateUsed(response, 'components/footer.html')
        self.assertContains(response, '<h1', count=1)
        self.assertContains(response, '<h1 id="norma-titulo">Norma de funcionamiento de TRUEC@</h1>', html=True)
        self.assertContains(response, (
            '<p>Estamos preparando este apartado, donde podrás consultar las normas de funcionamiento '
            'y las condiciones de uso de TRUEC@. Próximamente estará disponible el contenido completo.</p>'
        ), html=True)

    def test_norma_follows_faq_in_the_menu_and_only_the_current_page_is_active(self):
        for page in ('home', 'faq:public_list', 'norma'):
            with self.subTest(page=page):
                response = self.client.get(reverse(page))
                faq_current = ' aria-current="page"' if page == 'faq:public_list' else ''
                norma_current = ' aria-current="page"' if page == 'norma' else ''
                self.assertContains(response, (
                    f'<a href="{reverse("faq:public_list")}"{faq_current}>Preguntas frecuentes</a>'
                    f'<a href="{reverse("norma")}"{norma_current}>Norma</a>'
                ), count=1, html=True)
