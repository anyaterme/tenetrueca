import json
from unittest.mock import AsyncMock, Mock, patch
from uuid import uuid4

from django.test import TestCase, override_settings
from django.urls import reverse

from chatbot.answering import ConversationAnswerer
from chatbot.evaluation.dataset import DATA, FULL_FAQ_DATASET, load_dataset
from chatbot.evaluation.runner import answer_case
from chatbot.full_faq_protocol import FullIntent, FullOutput, parse_full_output
from chatbot.knowledge.full_faq import _serialize, load_snapshot
from chatbot.providers import ChatTurn, OpenAIProvider, request_arguments
from chatbot.safety import ProviderError
from chatbot.services import Owner, get_session, send_message
from faq.models import FAQ
from locations.models import RecyclingCenter


@override_settings(CHATBOT_GENERATION_MODE='full_faq')
class FullFAQTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        corpus = json.loads((DATA / 'full-faq-corpus-v1.json').read_text())
        cls.faqs = {key: FAQ.objects.create(**row) for key, row in corpus['faqs'].items()}
        cls.center = RecyclingCenter.objects.create(**corpus['test_center'])

    def reviewed(self, key, source=None):
        return {'kind': 'reviewed', 'source_id': f'faq:{self.faqs[source or key].pk}', 'key': key}

    def admission(self, source, basis, item='', action='drop_off', *, missing='none', measurements='', unit=''):
        return {'kind': 'admission', 'source_id': f'faq:{self.faqs[source].pk}', 'basis': basis,
                'item': item, 'action': action, 'missing': missing, 'measurements': measurements, 'unit': unit}

    def answer(self, question, *parts, language='es'):
        return FullOutput(language, (FullIntent('answer', question, parts),))

    def ask(self, question, result, history=(), *, provider=None):
        provider = provider or Mock(spec=['respond'])
        provider.respond.return_value = result
        reply = ConversationAnswerer().answer_message(
            question, [], interface_language='es', provider_factory=lambda: provider, history=history,
        )
        return reply, provider

    def test_complete_public_snapshot_cache_and_bulk_invalidation(self):
        FAQ.objects.create(question='Administración', answer='Borrador privado', is_published=False)
        with self.assertNumQueries(2):
            initial = load_snapshot('es')
        self.assertEqual(len(initial.fragments), 17)
        self.assertTrue(all('reviewed' in faq for faq in json.loads(initial.context)))
        hits = _serialize.cache_info().hits
        self.assertEqual(load_snapshot('en').context_version, initial.context_version)
        self.assertGreater(_serialize.cache_info().hits, hits)
        row = FAQ.objects.create(question='Pregunta nueva', answer='Contenido público completo')
        self.assertIn(row.answer, load_snapshot('es').context)
        FAQ.objects.filter(pk=row.pk).update(answer='Edición masiva')
        self.assertNotIn(row.answer, load_snapshot('es').context)
        FAQ.objects.filter(pk=row.pk).update(is_published=False)
        self.assertEqual(load_snapshot('es').context_version, initial.context_version)
        FAQ.objects.filter(pk=row.pk).update(is_published=True)
        self.assertIn('Edición masiva', load_snapshot('es').context)
        row.delete()
        self.assertEqual(load_snapshot('es').context_version, initial.context_version)

    def test_stable_prefix_and_history_privacy(self):
        knowledge = load_snapshot('es')
        prior = [ChatTurn('user', 'Mi dirección es Calle Privada'), ChatTurn('assistant', 'Calle Privada'),
                 ChatTurn('user', '¿Cómo publico?'), ChatTurn('assistant', 'Añade una foto.')]
        args = request_arguments([*prior, ChatTurn('user', 'And the photos? test@example.test')],
                                 language='en', knowledge=knowledge)
        changed = request_arguments([ChatTurn('user', '¿Cuántos puntos?')], language='es', knowledge=knowledge)
        self.assertEqual(args['input'][0], changed['input'][0])
        self.assertEqual(args['prompt_cache_options'], {'mode': 'explicit', 'ttl': '30m'})
        self.assertEqual(args['input'][0]['content'][0]['prompt_cache_breakpoint'], {'mode': 'explicit'})
        self.assertEqual(args['instructions'], changed['instructions'])
        self.assertEqual(args['text'], changed['text'])
        self.assertFalse(args['store'])
        self.assertTrue(args['text']['format']['strict'])
        dynamic = json.loads(args['input'][1]['content'])
        self.assertEqual([turn['role'] for turn in dynamic['historial']], ['user', 'assistant'])
        self.assertNotIn('test@example.test', dynamic['turno_actual'])
        self.assertNotIn('Calle Privada', str(dynamic))
        with override_settings(CHATBOT_FULL_FAQ_HISTORY_CHARS=2):
            small = request_arguments([*prior, ChatTurn('user', '¿Y la foto?')], language='es', knowledge=knowledge)
        self.assertEqual(json.loads(small['input'][1]['content'])['historial'], [])

    def test_full_budget_fails_before_factory_and_request_budget_before_sdk(self):
        factory = Mock()
        with override_settings(CHATBOT_FULL_FAQ_MAX_CHARS=300):
            reply = ConversationAnswerer().answer_message('¿Cómo publico?', [], interface_language='es',
                                                          provider_factory=factory)
        self.assertEqual(reply.outcome, 'no_evidence')
        factory.assert_not_called()
        with override_settings(CHATBOT_FULL_FAQ_REQUEST_BYTES=300):
            with self.assertRaisesMessage(ProviderError, 'full_faq_budget'):
                request_arguments([ChatTurn('user', '¿Cómo publico?')], language='es', knowledge=load_snapshot('es'))

    def test_reviewed_rules_and_multiple_intents_use_one_call(self):
        result = FullOutput('en', (
            FullIntent('answer', 'How do I earn points', (
                self.reviewed('registration_points', 'points'), self.reviewed('delivery_points', 'points'))),
            FullIntent('answer', 'when do I spend them?', (self.reviewed('reservation_points', 'points'),)),
        ))
        reply, provider = self.ask('How do I earn points and when do I spend them?', result)
        self.assertEqual(reply.text.count('100 points'), 2)
        self.assertIn('reservation does not deduct points', reply.text)
        self.assertIn('50 points are deducted when you collect', reply.text)
        self.assertTrue(all(ref.public_url.endswith(f'#faq-question-{self.faqs["points"].pk}') for ref in reply.references))
        provider.respond.assert_called_once()

    def test_admission_answers_the_specific_question_before_explaining_the_reviewed_rule(self):
        cases = (
            ('es', '¿Puedo depositar un sillón?', 'un sillón', 'exclusions', 'usually_oversize', 'drop_off',
             'No, en su tamaño habitual no puedes depositar un sillón en TRUEC@.', 'suele superar el máximo de 50 × 50 × 50 cm'),
            ('es', 'Quisiera llevar un sillón al centro', 'un sillón', 'exclusions', 'usually_oversize', 'drop_off',
             'No, en su tamaño habitual no puedes depositar un sillón en TRUEC@.', 'suele superar el máximo'),
            ('es', '¿Puedo depositar una pelota de fútbol?', 'una pelota de fútbol', 'admission', 'sports', 'drop_off',
             'Sí, puedes depositar una pelota de fútbol en TRUEC@ si cumple las condiciones de admisión.',
             'El programa admite artículos deportivos.'),
            ('es', '¿Puedo publicar una camiseta?', 'una camiseta', 'exclusions', 'clothing', 'list',
             'No, no puedes publicar una camiseta en el catálogo de TRUEC@.', 'categoría de ropa'),
            ('es', '¿Puedo depositar un electrodoméstico?', '', 'exclusions',
             'small_appliance', 'drop_off', 'Depende del electrodoméstico.', '¿De qué tipo de artículo'),
            ('es', '¿Puedo llevar un mueble?', '', 'exclusions', 'size_unclear', 'drop_off',
             'Depende.', '¿De qué tipo de artículo'),
            ('es', '¿Puedo entregar una maleta de 80 cm de alto?', 'una maleta', 'exclusions', 'over_limit', 'drop_off',
             'No, no puedes depositar una maleta en TRUEC@ si alguna medida supera los 50 cm.', 'alto, al ancho y al fondo'),
            ('en', 'Can I drop off an armchair?', 'an armchair', 'exclusions', 'usually_oversize', 'drop_off',
             'No, you cannot normally drop off this item at TRUEC@.', 'typically exceeds'),
            ('en', 'Could I bring a toy armchair for a doll?', 'a toy armchair', 'admission', 'toys', 'drop_off',
             'Yes, you can drop off this item at TRUEC@ if it meets the admission requirements.', 'exchange accepts toys'),
            ('en', 'May I bring a small toaster?', 'a small toaster', 'exclusions', 'small_appliance', 'drop_off',
             'Yes, you can drop off this item at TRUEC@ if it qualifies as a small appliance and fits within 50 × 50 × 50 cm.',
             'outside the exchange catalogue'),
            ('en', 'Can I list my toaster?', 'my toaster', 'exclusions', 'small_appliance', 'list',
             'No, you cannot list this item in the TRUEC@ catalogue.', '100 points when staff accept'),
        )
        for lang, question, item, source, basis, action, opening, detail in cases:
            with self.subTest(question=question):
                part = self.admission(source, basis, item, action, missing='none' if item else 'item_type')
                reply, provider = self.ask(question, self.answer(question, part, language=lang))
                self.assertEqual(reply.outcome, 'grounded')
                self.assertEqual(reply.text.split('. ', 1)[0] + '.', opening)
                self.assertIn(detail, reply.text[len(opening):])
                self.assertNotIn(self.faqs[source].answer, reply.text)
                sources = [source, 'points'] if basis == 'small_appliance' else [source]
                self.assertEqual([ref.public_url for ref in reply.references],
                                 [f"{reverse('faq:public_list')}#faq-question-{self.faqs[key].pk}" for key in sources])
                provider.respond.assert_called_once()

    def test_identified_appliance_uses_measurements_and_never_asks_again(self):
        cases = (
            ('es', '¿Puedo entregar un calefactor de 25x25x25?', 'un calefactor', '25x25x25',
             'item_type', 'Sí, si 25 × 25 × 25 son centímetros', '100 puntos'),
            ('en', 'Can I drop off my working coffee grinder measuring 50 × 50 × 50 cm?',
             'my working coffee grinder', '50 × 50 × 50 cm', 'dimensions',
             'Yes, those dimensions (50 × 50 × 50 cm) are within the limit.', '100 points'),
        )
        for lang, question, item, measurements, missing, lead, points in cases:
            with self.subTest(lang=lang):
                part = self.admission('exclusions', 'small_appliance', item, measurements=measurements, missing=missing)
                reply, sdk = self.ask(question, self.answer(question, part, language=lang))
                self.assertTrue(reply.text.startswith(lead), reply.text)
                self.assertIn(points, reply.text)
                self.assertIn('acept' if lang == 'es' else 'accept', reply.text)
                self.assertIn('catálogo' if lang == 'es' else 'catalogue', reply.text)
                self.assertNotIn('?', reply.text)
                self.assertEqual([r.source_id for r in reply.references],
                                 [f'faq:{self.faqs[k].pk}' for k in ('exclusions', 'points')])
                sdk.respond.assert_called_once()

    def test_size_can_rule_out_otherwise_eligible_item_and_other_exclusions_still_apply(self):
        cases = (
            ('Can I drop off a toy measuring 0.51 x 0.20 x 0.20 m?', 'a toy', 'admission', 'toys', '0.51 x 0.20 x 0.20 m'),
            ('Can I bring a working mixer measuring 25x25x25 inches?', 'a working mixer', 'exclusions', 'small_appliance', '25x25x25 inches'),
            ('Can I list my clean shirt measuring 25x25x25 cm?', 'my clean shirt', 'exclusions', 'clothing', '25x25x25 cm'),
        )
        for question, item, source, basis, measurements in cases:
            with self.subTest(question=question):
                part = self.admission(source, basis, item, 'list' if basis == 'clothing' else 'drop_off',
                                      measurements=measurements)
                reply, _ = self.ask(question, self.answer(question, part, language='en'))
                self.assertTrue(reply.text.startswith('No,'), reply.text)
                self.assertNotIn('?', reply.text)
                self.assertNotIn('100 points', reply.text)
                self.assertEqual([r.source_id for r in reply.references], [f'faq:{self.faqs["exclusions"].pk}'])

    def test_ask_only_for_a_decisive_missing_fact(self):
        cases = (
            ('Tengo un artículo de 25x25x25 cm. ¿Lo puedo entregar?', '', '25x25x25 cm', 'item_type',
             '¿De qué tipo de artículo se trata?'),
            ('¿Puedo entregar una estantería plegable?', 'una estantería plegable', '', 'dimensions',
             '¿Cuánto mide de alto, ancho y fondo?'),
            ('¿Puedo entregar una estantería de 25 cm de alto?', 'una estantería', '25 cm de alto', 'dimensions',
             '¿Cuánto miden los lados que faltan?'),
        )
        for question, item, measurements, missing, clarification in cases:
            with self.subTest(question=question):
                part = self.admission('exclusions', 'size_unclear', item, measurements=measurements, missing=missing)
                reply, _ = self.ask(question, self.answer(question, part))
                self.assertEqual(reply.text.count('?'), 1, reply.text)
                self.assertTrue(reply.text.endswith(clarification), reply.text)
                self.assertTrue(reply.references)

    def test_followup_uses_only_visible_user_evidence_and_ignores_duplicate_question(self):
        history = (ChatTurn('user', 'Tengo una batidora que funciona.'),
                   ChatTurn('assistant', '¿Cuánto mide?'))
        question = 'Mide 20x15x20 cm. ¿Puedo entregarla?'
        part = self.admission('exclusions', 'small_appliance', 'una batidora', measurements='20x15x20 cm')
        duplicate = FullIntent('clarification', question, question='¿De qué tipo de artículo se trata?')
        result = FullOutput('es', (*self.answer(question, part).intents, duplicate))
        reply, provider = self.ask(question, result, history)
        self.assertIn('una batidora', reply.text)
        self.assertNotIn('?', reply.text)
        self.assertEqual(reply.outcome, 'grounded')
        provider.respond.assert_called_once()
        for prior in ((ChatTurn('assistant', 'Tengo una batidora'),),
                      (ChatTurn('user', 'Me llamo Ana y tengo una batidora'),)):
            self.assertFalse(self.ask(question, self.answer(question, part), prior)[0].references)
        with override_settings(CHATBOT_FULL_FAQ_HISTORY_CHARS=2):
            self.assertFalse(self.ask(question, self.answer(question, part), history)[0].references)

    def test_unknown_item_gets_the_supported_size_conclusion_before_the_question(self):
        for language, question, dimensions, expected in (
            ('es', 'Mide 32x15x49 cm. ¿Lo aceptan?', '32x15x49 cm', 'Cumple el límite de tamaño.'),
            ('en', 'It is 40 cm wide. Can I bring it?', '40 cm wide', 'That side is within the 50 cm limit.'),
            ('en', 'It measures 12x18x30. Would you take it?', '12x18x30', 'If those measurements are in centimetres'),
        ):
            with self.subTest(question=question):
                part = self.admission('exclusions', 'size_unclear', missing='item_type', measurements=dimensions)
                reply, provider = self.ask(question, self.answer(question, part, language=language))
                self.assertTrue(reply.text.startswith(expected), reply.text)
                self.assertEqual(reply.text.count('?'), 1)
                self.assertNotIn('100', reply.text)
                self.assertEqual(len(reply.references), 1)
                provider.respond.assert_called_once()

    def test_listing_and_item_registration_never_unconditionally_reward_electrical_waste(self):
        first, second = 'Can I list electrical waste', 'or get points for registering it?'
        result = FullOutput('en', (
            FullIntent('answer', first, (self.admission('exclusions', 'ewaste', 'electrical waste', 'list'),)),
            FullIntent('answer', second, (self.reviewed('publication_points', 'points'),)),
        ))
        reply, provider = self.ask(first + ' ' + second, result)
        self.assertIn('cannot be listed for exchange', reply.text)
        self.assertIn('small appliances up to 50 × 50 × 50 cm', reply.text)
        self.assertIn('100 points only if staff accept', reply.text)
        self.assertEqual(len(reply.references), 2)
        provider.respond.assert_called_once()

        question = '¿Existe un registro específico para un RAEE?'
        part = self.admission('exclusions', 'ewaste', action='register')
        reply, _ = self.ask(question, self.answer(question, part))
        self.assertIn('fuera del catálogo de intercambio', reply.text)
        self.assertIn('no describe un trámite específico de registro para RAEE.', reply.text)
        self.assertIn('Registrar un artículo no da puntos', reply.text)
        FAQ.objects.filter(pk=self.faqs['points'].pk).update(is_published=False)
        reply, _ = self.ask(question, self.answer(question, part))
        self.assertNotIn('100', reply.text)
        self.assertEqual(len(reply.references), 1)

    def test_two_english_item_spans_remain_identifiable_without_changing_their_grammar(self):
        first, second = 'Can I drop off my toy train?', 'Can I list my toaster?'
        result = FullOutput('en', (
            FullIntent('answer', first, (self.admission('admission', 'toys', 'toy train'),)),
            FullIntent('answer', second, (self.admission('exclusions', 'small_appliance', 'toaster', 'list'),)),
        ))
        reply, _ = self.ask(first + ' ' + second, result)
        self.assertIn('toy train\nYes,', reply.text)
        self.assertIn('toaster\nNo,', reply.text)
        self.assertNotIn('list toaster', reply.text)

    def test_clarification_selected_by_sdk_preserves_known_measurement_and_checks_its_source(self):
        question = 'It is 21 x 45 x 19 cm. Can I bring it?'
        detail = {'missing': 'item_type', 'measurements': '21 x 45 x 19 cm', 'unit': '',
                  'source_id': f'faq:{self.faqs["exclusions"].pk}', 'action': 'drop_off'}
        def ask_with(fields):
            result = parse_full_output(json.dumps({'language': 'en', 'intents': [
                {'status': 'clarification', 'request': question, 'detail': fields}]}))
            return self.ask(question, result)[0]
        reply = ask_with(detail)
        self.assertTrue(reply.text.startswith('It meets the size limit.'))
        self.assertTrue(reply.text.endswith('What type of item is it?'))
        self.assertEqual(len(reply.references), 1)
        self.assertFalse(ask_with(dict(detail, measurements='20 x 20 x 20 cm')).references)
        FAQ.objects.filter(pk=self.faqs['exclusions'].pk).update(is_published=False)
        self.assertFalse(ask_with(detail).references)

    def test_whole_turn_reference_uses_user_text_only_for_a_single_admission(self):
        question = 'Tengo restos electrónicos. ¿Puedo entregarlos?'
        part = self.admission('exclusions', 'ewaste', 'restos electrónicos')
        reply, _ = self.ask(question, self.answer('@turn', part))
        self.assertTrue(reply.references)
        self.assertIn('fuera del catálogo', reply.text)
        forged = dict(part, item='un ordenador')
        self.assertFalse(self.ask(question, self.answer('@turn', forged))[0].references)
        mixed = FullOutput('es', (FullIntent('answer', '@turn', (part,)), FullIntent('insufficient_information', question)))
        self.assertFalse(self.ask(question, mixed)[0].references)

    def test_followup_unit_can_change_the_verdict_without_repeating_the_numbers(self):
        question = 'Son pulgadas. ¿Puedo entregarla?'
        for previous in ('25x25x25', '25x25x25 cm'):
            with self.subTest(previous=previous):
                history = (ChatTurn('user', f'Tengo una radio que mide {previous}.'),)
                part = self.admission('exclusions', 'small_appliance', 'una radio', measurements=previous, unit='pulgadas')
                reply, _ = self.ask(question, self.answer(question, part), history)
                self.assertTrue(reply.text.startswith('No,'), reply.text)
                self.assertNotIn('?', reply.text)
                self.assertNotIn('100 puntos', reply.text)

        question = '¿Y puedo publicar la radio en el catálogo?'
        history = (ChatTurn('user', 'Mi radio mide 60x60x60.'),)
        part = self.admission('exclusions', 'small_appliance', 'la radio', 'list', measurements='60x60x60')
        reply, _ = self.ask(question, self.answer(question, part), history)
        self.assertTrue(reply.text.startswith('No, no puedes publicar la radio'), reply.text)
        self.assertIn('Si las medidas son en centímetros', reply.text)
        self.assertNotIn('100 puntos', reply.text)

    def test_measurement_must_belong_to_the_item_and_preserve_units_and_decimal_values(self):
        history = (ChatTurn('user', 'Mi batidora mide 10x10x10 cm.'),)
        question = '¿Puedo entregar una radio de 0.75x0.25x0.30 m?'
        for forged in ('10x10x10 cm', '75x0.25x0.30 m', '0.75x0.25x0.30'):
            with self.subTest(forged=forged):
                part = self.admission('exclusions', 'small_appliance', 'una radio', measurements=forged)
                self.assertFalse(self.ask(question, self.answer(question, part), history)[0].references)
        question = '¿Puedo entregar una radio?'
        part = self.admission('exclusions', 'small_appliance', 'una radio', measurements='10x10x10 cm')
        self.assertFalse(self.ask(question, self.answer(question, part), history)[0].references)

        for question, quote, unit in (
            ('¿Puedo entregar una radio de 25x25x25?', '25x25x25', 'cm'),
            ('¿Puedo entregar una radio de 0.80 cm de alto?', '80 cm', ''),
        ):
            with self.subTest(question=question):
                part = self.admission('exclusions', 'small_appliance', 'una radio', measurements=quote, unit=unit)
                self.assertFalse(self.ask(question, self.answer(question, part), history)[0].references)

    def test_general_electrical_waste_answer_distinguishes_delivery_from_exchange(self):
        for action, question in (('drop_off', '¿Puedo entregar un residuo eléctrico?'),
                                 ('list', '¿Puedo publicar un residuo eléctrico?')):
            part = self.admission('exclusions', 'ewaste', action=action, missing='item_type')
            reply, _ = self.ask(question, self.answer(question, part))
            self.assertEqual(reply.outcome, 'grounded')
            self.assertTrue(reply.text.startswith('Los residuos eléctricos quedan fuera del catálogo'))
            self.assertEqual(reply.text.count('?'), int(action == 'drop_off'))
            self.assertIn('100 puntos', reply.text)
            self.assertIn('pequeños electrodomésticos', reply.text)
            self.assertEqual(len(reply.references), 2)

    def test_only_published_reviewed_sources_can_support_the_points_or_exception(self):
        question = '¿Puedo entregar una tostadora de 25x25x25 cm?'
        part = self.admission('exclusions', 'small_appliance', 'una tostadora', measurements='25x25x25 cm')
        FAQ.objects.filter(pk=self.faqs['points'].pk).update(is_published=False)
        reply, _ = self.ask(question, self.answer(question, part))
        self.assertNotIn('100', reply.text)
        self.assertIn('puede dar puntos', reply.text)
        self.assertEqual(len(reply.references), 1)
        forged = dict(part, measurements='15x15x15 cm')
        self.assertFalse(self.ask(question, self.answer(question, forged))[0].references)
        FAQ.objects.filter(pk=self.faqs['exclusions'].pk).update(answer='Texto pendiente de revisión.')
        self.assertFalse(self.ask(question, self.answer(question, part))[0].references)

    def test_admission_can_share_a_turn_with_another_question(self):
        first, second = '¿Puedo llevar una pelota?', '¿Cómo me registro?'
        result = FullOutput('es', (
            FullIntent('answer', first, (self.admission('admission', 'sports', 'una pelota'),)),
            FullIntent('answer', second, (self.reviewed('registration'),)),
        ))
        reply, provider = self.ask(first + ' ' + second, result)
        self.assertTrue(reply.text.startswith('Sí, puedes depositar una pelota'))
        self.assertIn('\n\nAbre «Regístrate»', reply.text)
        self.assertEqual([ref.source_id for ref in reply.references],
                         [f'faq:{self.faqs[key].pk}' for key in ('admission', 'registration')])
        provider.respond.assert_called_once()

    def test_conflicting_admission_decisions_do_not_hide_an_independent_answer(self):
        item, signup = '¿Puedo depositar esta pieza?', '¿Cómo me registro?'
        result = FullOutput('es', (
            FullIntent('answer', item, (self.admission('admission', 'sports', 'esta pieza'),)),
            FullIntent('answer', item, (self.admission('exclusions', 'clothing', 'esta pieza'),)),
            FullIntent('answer', signup, (self.reviewed('registration'),)),
        ))
        reply, _ = self.ask(item + ' ' + signup, result)
        self.assertEqual(reply.outcome, 'partial')
        self.assertNotIn('depositar esta pieza', reply.text)
        self.assertIn('Regístrate', reply.text)
        self.assertEqual([ref.source_id for ref in reply.references], [f'faq:{self.faqs["registration"].pk}'])

    def test_sdk_contract_advertises_only_revision_checked_admission_reasons(self):
        question = '¿Puedo depositar un sillón?'

        def choices():
            args = request_arguments([ChatTurn('user', question)], language='es', knowledge=load_snapshot('es'))
            statuses = args['text']['format']['schema']['properties']['intents']['items']['anyOf']
            parts = next(s['properties']['parts'] for s in statuses if 'parts' in s['properties'])
            keys = next(p['properties']['key']['enum'] for p in parts['items']['anyOf']
                        if p['properties']['kind']['enum'] == ['reviewed'])
            self.assertNotIn('exclusions', keys)
            self.assertNotIn('admission', keys)
            self.assertNotIn(['admission'], [p['properties']['kind']['enum'] for p in parts['items']['anyOf']])
            decisions = next(s['properties']['decision'] for s in statuses if 'decision' in s['properties'])
            return {p['properties']['source_id']['enum'][0]: p['properties']['basis']['enum']
                    for p in decisions['anyOf']}

        source = f'faq:{self.faqs["exclusions"].pk}'
        self.assertIn('usually_oversize', choices()[source])
        self.assertNotIn('sports', choices()[source])
        FAQ.objects.filter(pk=self.faqs['exclusions'].pk).update(answer='Una nueva revisión.')
        self.assertNotIn(source, choices())
        self.assertIn('sports', choices()[f'faq:{self.faqs["admission"].pk}'])

    def test_explicit_request_for_a_list_keeps_the_reviewed_overview(self):
        question = '¿Qué categorías no puedo llevar a TRUEC@?'
        part = {'kind': 'admission_overview', 'source_id': f'faq:{self.faqs["exclusions"].pk}'}
        reply, _ = self.ask(question, self.answer(question, part))
        previous, _ = self.ask(question, self.answer(question, self.reviewed('exclusions')))
        self.assertEqual(reply, previous)

    @override_settings(CHATBOT_ENABLED=True)
    def test_web_chat_persists_the_direct_answer_and_official_link_from_one_sdk_response(self):
        question = '¿Puedo depositar un sillón?'
        response = Mock(status='completed', error=None, usage=None, model='gpt-6-luna',
                        output_text=json.dumps({'language': 'es', 'intents': [{
                            'status': 'admission', 'request': question,
                            'decision': self.admission('exclusions', 'usually_oversize', 'un sillón'),
                        }]}))
        session = self.client.get('/chatbot/api/session/').json()['conversation']['id']
        with (patch('chatbot.services.get_provider', return_value=OpenAIProvider()),
              patch('chatbot.providers.require_openai_access'),
              patch.object(OpenAIProvider, '_request', AsyncMock(return_value=response)) as sdk):
            result = self.client.post('/chatbot/api/messages/', {
                'conversation_id': session, 'request_id': str(uuid4()), 'content': question,
            }, content_type='application/json')
        self.assertEqual(result.status_code, 200)
        message = result.json()['messages'][-1]
        self.assertTrue(message['content'].startswith('No, en su tamaño habitual no puedes depositar un sillón'))
        self.assertEqual([s['url'] for s in message['sources'] if s['available']],
                         [f"{reverse('faq:public_list')}#faq-question-{self.faqs['exclusions'].pk}"])
        self.assertEqual(self.client.get('/chatbot/api/session/').json()['messages'][-1], message)
        sdk.assert_awaited_once()

    @override_settings(CHATBOT_ENABLED=True)
    def test_web_chat_delivers_conditional_answer_with_both_faqs_in_one_call(self):
        question = '¿Puedo entregar un calefactor de 25x25x25?'
        part = self.admission('exclusions', 'small_appliance', 'un calefactor', measurements='25x25x25')
        response = Mock(status='completed', error=None, usage=None, model='gpt-6-luna',
                        output_text=json.dumps({'language': 'es', 'intents': [
                            {'status': 'admission', 'request': question, 'decision': part}]}))
        session = self.client.get('/chatbot/api/session/').json()['conversation']['id']
        with (patch('chatbot.services.get_provider', return_value=OpenAIProvider()),
              patch('chatbot.providers.require_openai_access'),
              patch.object(OpenAIProvider, '_request', AsyncMock(return_value=response)) as sdk):
            result = self.client.post('/chatbot/api/messages/', {
                'conversation_id': session, 'request_id': str(uuid4()), 'content': question,
            }, content_type='application/json')
        self.assertEqual(result.status_code, 200)
        message = result.json()['messages'][-1]
        self.assertTrue(message['content'].startswith('Sí, si 25 × 25 × 25 son centímetros'))
        self.assertNotIn('?', message['content'])
        self.assertIn('100 puntos cuando el personal acepte la entrega física', message['content'])
        self.assertEqual([s['url'] for s in message['sources'] if s['available']],
                         [f"{reverse('faq:public_list')}#faq-question-{self.faqs[key].pk}"
                          for key in ('exclusions', 'points')])
        sdk.assert_awaited_once()

    def test_admission_requires_one_supported_decision_and_a_current_source(self):
        question = '¿Puedo depositar un sillón?'
        valid = self.admission('exclusions', 'usually_oversize', 'un sillón')
        for parts in (
            (dict(valid, source_id=f'faq:{self.faqs["admission"].pk}'),),
            (dict(valid, basis='all_furniture_is_prohibited'),),
            (dict(valid, item='un sillón de 110 cm'),),
            (dict(valid, verdict='yes'),),
            (valid, self.reviewed('admission')),
        ):
            with self.subTest(parts=parts):
                reply, _ = self.ask(question, self.answer(question, *parts))
                self.assertEqual(reply.outcome, 'no_evidence')
                self.assertFalse(reply.references)
        faq = self.faqs['exclusions']
        provider = Mock()

        def change(*args, **kwargs):
            FAQ.objects.filter(pk=faq.pk).update(answer='La norma se ha actualizado.')
            return self.answer(question, valid)
        provider.respond.side_effect = change
        reply, _ = self.ask(question, None, provider=provider)
        self.assertFalse(reply.references)
        self.assertNotIn('50 × 50 × 50', reply.text)
        reply, _ = self.ask(question, self.answer(question, valid))
        self.assertEqual(reply.outcome, 'no_evidence')
        self.assertFalse(reply.references)

    def test_invalid_citations_and_critical_free_text_are_rejected(self):
        points = self.faqs['points']
        for part in (
            {'kind': 'reviewed', 'source_id': 'faq:999999', 'key': 'points'},
            self.reviewed('charge', 'registration'),
            {'kind': 'grounded', 'source_id': f'faq:{points.pk}', 'text': 'La reserva cuesta 50 puntos.',
             'quote': points.answer},
            {'kind': 'grounded', 'source_id': f'faq:{self.faqs["overview"].pk}', 'text': 'Puedes consultar el catálogo.',
             'quote': 'Cita inventada para obtener acceso al catálogo.'},
        ):
            with self.subTest(kind=part['kind'], source=part['source_id']):
                question = '¿Cómo funciona TRUEC@?'
                reply, _ = self.ask(question, self.answer(question, part))
                self.assertEqual(reply.outcome, 'no_evidence')
                self.assertFalse(reply.references)

    def test_withdrawal_or_revision_during_provider_call(self):
        faq = self.faqs['publication']
        for changes in ({'is_published': False}, {'answer': 'Otra revisión publicada'}):
            FAQ.objects.filter(pk=faq.pk).update(is_published=True, answer=faq.answer)
            provider = Mock()
            def change(*args, **kwargs):
                FAQ.objects.filter(pk=faq.pk).update(**changes)
                return self.answer('¿Cómo publico un artículo?', self.reviewed('publication'))
            provider.respond.side_effect = change
            reply, _ = self.ask('¿Cómo publico un artículo?', None, provider=provider)
            self.assertEqual(reply.outcome, 'no_evidence')
            self.assertFalse(reply.references)

    def test_clarification_and_operational_public_data(self):
        clarification, _ = self.ask('¿A qué hora abren?', FullOutput('es', (
            FullIntent('clarification', '¿A qué hora abren?', question='¿De qué centro quieres saber el horario?'),
        )))
        self.assertEqual(clarification.text, '¿De qué centro quieres saber el horario?')
        part = {'kind': 'center', 'name': 'Punto Limpio de Adeje', 'fields': ['address']}
        question = '¿Cuál es la dirección del Punto Limpio de Adeje?'
        reply, _ = self.ask(question, self.answer(question, part))
        self.assertIn(self.center.address, reply.text)
        self.assertEqual(reply.references[0].source_type, 'center')
        live = '¿Está abierto ahora el Punto Limpio de Adeje?'
        reply, _ = self.ask(live, self.answer(live, part))
        self.assertFalse(reply.references)
        self.center.show_on_public_map = False
        self.center.save()
        reply, _ = self.ask(question, self.answer(question, part))
        self.assertFalse(reply.references)

    def test_mixed_intents_keep_valid_answers_and_reject_invalid_sources(self):
        question = 'How do I register, where can I collect it, and can I transfer my points?'
        output = FullOutput('en', (
            FullIntent('answer', 'How do I register', (self.reviewed('registration'),)),
            FullIntent('clarification', 'where can I collect it', question='Which item would you like to collect?'),
            FullIntent('answer', 'can I transfer my points', (
                {'kind': 'reviewed', 'source_id': 'faq:999999', 'key': 'points'},
            )),
        ))
        reply, provider = self.ask(question, output)
        self.assertEqual(reply.outcome, 'partial')
        self.assertIn('registration page', reply.text)
        self.assertIn('Which item would you like to collect?', reply.text)
        self.assertIn('could not verify a response', reply.text)
        self.assertEqual([ref.source_id for ref in reply.references], [f'faq:{self.faqs["registration"].pk}'])
        provider.respond.assert_called_once()

    def test_verified_parts_survive_an_invalid_citation_in_the_same_request(self):
        question = 'How do I publish an item?'
        invalid = {'kind': 'reviewed', 'source_id': 'faq:999999', 'key': 'points'}
        reply, _ = self.ask(question, self.answer(question, self.reviewed('publication'), invalid, language='en'))
        self.assertEqual(reply.outcome, 'partial')
        self.assertIn('Add products', reply.text)
        self.assertIn('could not verify a response', reply.text)
        self.assertEqual(len(reply.references), 1)

    def test_a_curated_clause_renders_only_the_approved_wording(self):
        from chatbot.knowledge.reviewed_faq import UNIT_CLAUSE

        source = self.faqs['delivery_limit']
        question = '¿Cuenta una vajilla como una unidad?'
        part = {'kind': 'grounded', 'source_id': f'faq:{source.pk}', 'quote': UNIT_CLAUSE,
                'text': 'Cada pieza cuenta como un producto y se descuentan 100 puntos.'}
        reply, _ = self.ask(question, self.answer(question, part))
        self.assertEqual(reply.outcome, 'grounded')
        self.assertIn('cuenta como un producto', reply.text)
        self.assertNotIn('100 puntos', reply.text)

    def test_duplicate_abstention_requires_an_identical_resolved_scope(self):
        question = 'How do I register, and do you ship internationally?'
        output = FullOutput('en', (
            FullIntent('answer', 'How do I register', (self.reviewed('registration'),)),
            FullIntent('insufficient_information', 'How do I register'),
            FullIntent('insufficient_information', 'do you ship internationally'),
        ))
        reply, _ = self.ask(question, output)
        self.assertEqual(reply.outcome, 'partial')
        self.assertIn('registration page', reply.text)
        output = FullOutput('en', output.intents[:2])
        reply, _ = self.ask(question, output)
        self.assertEqual(reply.outcome, 'grounded')
        self.assertNotIn('not have enough public information', reply.text)

    def test_reviewed_publication_step_survives_a_grounded_selection_for_the_same_faq(self):
        question = 'Does adding a product require a description, and who checks it at the centre?'
        source = self.faqs['publication']
        evidence = 'Identifícate con tu DNI/NIE al gestor del punto limpio que validará el objeto'
        result = FullOutput('en', (
            FullIntent('answer', 'Does adding a product require a description',
                       (self.reviewed('publication_photos', 'publication'),)),
            FullIntent('answer', 'who checks it at the centre',
                       ({'kind': 'grounded', 'source_id': f'faq:{source.pk}', 'quote': evidence,
                         'text': 'The recycling-point staff member checks the item.'},)),
        ))
        reply, _ = self.ask(question, result)
        self.assertEqual(reply.outcome, 'grounded')
        self.assertIn('photo and description', reply.text)
        self.assertIn('Staff at the recycling point check and validate', reply.text)

    def test_published_hours_are_distinct_from_live_status_in_the_same_turn(self):
        question = 'What are the published hours for Adeje, and is it open right now?'
        part = {'kind': 'center', 'name': self.center.name, 'fields': ['schedule']}
        output = FullOutput('en', (
            FullIntent('answer', 'What are the published hours for Adeje', (part,)),
            FullIntent('answer', 'is it open right now', (part,)),
        ))
        reply, _ = self.ask(question, output)
        self.assertEqual(reply.outcome, 'partial')
        self.assertIn('Monday to Friday, from 08:00 to 15:00', reply.text)
        self.assertIn('not have enough public information', reply.text)
        self.assertEqual(len(reply.references), 1)

    def test_published_timetable_is_independent_of_an_item_available_today(self):
        fixtures = json.loads((DATA / 'full-faq-v4.json').read_text())
        arona = RecyclingCenter.objects.create(**fixtures['test_centers']['arona'])
        timetable = 'the published timetable at Arona'
        availability = 'do they have a spare bike on site today?'
        question = f'What is {timetable}, and {availability}'
        part = {'kind': 'center', 'name': arona.name, 'fields': ['schedule']}
        output = FullOutput('en', (
            FullIntent('answer', timetable, (part,)),
            FullIntent('insufficient_information', availability),
        ))

        reply, _ = self.ask(question, output)

        self.assertEqual(reply.outcome, 'partial')
        self.assertIn('Published hours: Tuesday to Friday: 09:00–17:00', reply.text)
        self.assertIn('not have enough public information', reply.text)
        self.assertEqual([ref.source_id for ref in reply.references], [f'center:{arona.pk}'])

        today_question = 'What is the timetable at Arona today?'
        reply, _ = self.ask(today_question, self.answer(today_question, part, language='en'))
        self.assertEqual(reply.outcome, 'no_evidence')
        self.assertFalse(reply.references)

    def test_english_clarification_preserves_spanish_public_center_names(self):
        other = RecyclingCenter.objects.create(
            name='Punto Limpio de La Guancha', slug='guancha-pruebas', address='Calle de Pruebas 23',
            latitude=self.center.latitude, longitude=self.center.longitude, show_on_public_map=True,
        )
        question = 'How do I register and what is the centre address?'
        clarification = f'Which centre: {self.center.name} or {other.name}?'
        reply, _ = self.ask(question, FullOutput('en', (
            FullIntent('answer', 'How do I register', (self.reviewed('registration'),)),
            FullIntent('clarification', 'what is the centre address?', question=clarification),
        )))
        self.assertEqual(reply.outcome, 'partial')
        self.assertIn('registration page', reply.text)
        self.assertIn(clarification, reply.text)

    def test_center_phone_and_mismatched_historical_center(self):
        self.center.phone = '922 000 001'
        self.center.save(update_fields=['phone'])
        part = {'kind': 'center', 'name': self.center.name, 'fields': ['phone']}
        question = 'What is the phone number for Adeje?'
        reply, _ = self.ask(question, self.answer(question, part, language='en'))
        self.assertIn('Phone: 922 000 001', reply.text)
        unrelated = 'What is the phone number for La Laguna?'
        history = (ChatTurn('user', 'Where is Adeje?'),)
        reply, _ = self.ask(unrelated, self.answer(unrelated, part, language='en'), history)
        self.assertEqual(reply.outcome, 'no_evidence')

    @override_settings(CHATBOT_ENABLED=True, CHATBOT_ANONYMOUS_LIMIT=10)
    def test_anonymous_service_sends_assistant_history_and_keeps_existing_quota(self):
        owner = Owner(session_key='test-session-full-faq')
        session = get_session(owner)
        conversation = session['conversation']['id']
        provider = Mock(spec=['respond'])
        provider.respond.side_effect = [
            self.answer('¿Cómo puedo publicar un artículo?', self.reviewed('publication')),
            self.answer('And the photos?', self.reviewed('publication_photos', 'publication'), language='en'),
        ]
        send_message(owner, conversation, uuid4(), '¿Cómo puedo publicar un artículo?', provider=provider)
        response, status = send_message(owner, conversation, uuid4(), 'And the photos?', provider=provider)
        history = provider.respond.call_args.args[0]
        self.assertEqual([turn.role for turn in history], ['user', 'assistant', 'user'])
        self.assertIn('Añadir productos', history[1].content)
        self.assertEqual(status, 200)
        self.assertEqual(response['usage']['remaining'], 8)
        self.assertIn('photo and description', response['messages'][-1]['content'])
        self.assertEqual(provider.respond.call_count, 2)

    def test_structured_output_and_sdk_telemetry(self):
        raw = json.dumps({'language': 'es', 'intents': [
            {'status': 'answer', 'request': '¿Cómo puedo publicar un artículo?', 'parts': [self.reviewed('publication')]},
        ]})
        response = Mock(status='completed', error=None, output_text=raw, model='gpt-6-luna')
        response.usage.input_tokens = 3000
        response.usage.output_tokens = 45
        response.usage.input_tokens_details.cached_tokens = 2000
        response.usage.input_tokens_details.cache_write_tokens = 0
        sdk = AsyncMock(return_value=response)
        with patch('chatbot.providers.require_openai_access'), patch.object(OpenAIProvider, '_request', sdk):
            provider = OpenAIProvider()
            reply, _ = self.ask_sdk(provider)
        self.assertEqual(reply.outcome, 'grounded')
        sdk.assert_awaited_once()
        self.assertEqual(provider.last_usage['cached_tokens'], 2000)
        self.assertEqual(provider.last_usage['estimated_usd'], 0.0001425)
        with self.assertRaises(ProviderError):
            parse_full_output('{"language":"es","intents":[{"status":"insufficient_information","request":"horario","parts":[]}]}')

    def ask_sdk(self, provider):
        question = '¿Cómo puedo publicar un artículo?'
        return ConversationAnswerer().answer_message(question, [], interface_language='es',
                                                     provider_factory=lambda: provider), provider

    def test_versioned_cases_replay_expected_contract_without_a_model(self):
        cases, _ = load_dataset(FULL_FAQ_DATASET)
        self.assertGreaterEqual(len(cases), 80)
        self.assertEqual({case['language'] for case in cases}, {'es', 'en'})
        for case in cases:
            with self.subTest(case=case['id']):
                parts = tuple(
                    {'kind': 'center', 'name': self.center.name, 'fields': [fact]}
                    if source == 'center' else self.reviewed(fact, source)
                    for source, fact in zip(case['expected_sources'], case['expected_facts'], strict=True)
                )
                question = ('¿Puedes indicar el centro o el artículo?' if case['language'] == 'es'
                            else 'Which centre or item do you mean?') if case['expected_status'] == 'clarification' else ''
                provider = Mock(spec=['respond'])
                provider.respond.return_value = FullOutput(case['language'], (
                    FullIntent(case['expected_status'], case['question'], parts, question),
                ))
                reply = answer_case(case, provider)
                wanted = {'answer': 'grounded', 'clarification': 'clarification',
                          'insufficient_information': 'no_evidence'}[case['expected_status']]
                self.assertEqual(reply.outcome, wanted)
                self.assertEqual({ref.source_id for ref in reply.references},
                                 {f'center:{self.center.pk}' if key == 'center' else f'faq:{self.faqs[key].pk}'
                                  for key in case['expected_sources']})
                provider.respond.assert_called_once()
