import { describe, expect, test } from 'vitest';
import { VIEW, viewWith } from './fake';
import { ofConfigMap, ofDeployment, ofJob, ofRoute, ofService } from './summaries';

describe('ofDeployment', () => {
    test('says the agent, the replicas and the values that the manifest sets', () => {
        expect(ofDeployment(VIEW.deployments!.collector!)).toEqual({
            what: 'Collector ×1', given: 'interval 1.0, source from ConfigMap site',
        });
        expect(ofDeployment(VIEW.deployments!.publisher!)).toEqual({ what: 'Publisher ×1', given: '' });
        // As it may be in the YAML.
        expect(ofDeployment({ agent: 'App' }).what).toBe('App');
    });

    test('names the key only when it is not the one of the field', () => {
        const { deployments } = viewWith(view => {
            view.deployments.publisher!.configRefs = {
                topic: { configMap: 'site', key: 'source' },
                limit: { configMap: 'site', key: 'limit' },
            };
        });
        expect(ofDeployment(deployments!.publisher!).given)
            .toBe('topic from ConfigMap site.source, limit from ConfigMap site');
    });

    test('says what it waits for', () => {
        expect(ofDeployment({ agent: 'App', replicas: 0, dependsOn: ['db', 'cache'] }))
            .toEqual({ what: 'App ×0', given: 'depends on db, cache' });
    });

    test('a value that is empty, of many lines or long takes the room of a word or a few', () => {
        const { given } = ofDeployment({
            agent: 'App', replicas: 1,
            config: {
                prefix: { string: '' }, query: { string: 'select *\n  from orders\n' },
                rules: { text: `[${'1, '.repeat(200)}1]` }, last: { text: '5' },
            },
        });
        expect(given).toMatch(/^prefix empty, query select \* from orders, rules \[1, 1, .*…, last 5$/);
        expect(given.length).toBeLessThan(130);
    });
});

describe('ofJob', () => {
    test('says no replicas, and nothing that every Job has', () => {
        const job = { agent: 'Export', maxAttempts: 1, start: 'auto', config: { url: { string: 'a' } } };
        expect(ofJob(job)).toEqual({ what: 'Export', given: 'url a' });
        expect(ofJob({ agent: 'Export' })).toEqual({ what: 'Export', given: '' });
    });

    test('says how it starts and how many times it is tried', () => {
        expect(ofJob({ agent: 'Export', maxAttempts: 3, start: 'manual' }).given)
            .toBe('start manual, attempts 3');
    });
});

test('a ConfigMap is its values', () => {
    expect(ofConfigMap(VIEW.configMaps!.site!)).toEqual({ what: 'source floor-2, limit 10.0', given: '' });
    expect(ofConfigMap({}).what).toBe('No values');
});

test('a Service is its Deployment, a Route its Service and what can be called', () => {
    expect(ofService(VIEW.services!.app!)).toEqual({ what: 'collector', given: '' });
    const [, news] = VIEW.gateway!.routes!;
    expect(ofRoute(news!)).toEqual({ what: 'news', given: 'read(), list()' });
    expect(ofRoute({ path: '/x', service: 'news', capabilities: [] }).given).toBe('no capabilities');
});
